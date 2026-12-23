#!/usr/bin/env python3
"""
Croissant Metadata Harvester & Sync Engine

A smart, incremental harvester for Dataverse Croissant ML and standard metadata records.
Uses Typer for CLI interface and Rich for terminal visualizations.
"""

import csv
import hashlib
import io
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.parse
import warnings
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import requests
import typer
from dotenv import find_dotenv, load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.table import Table
from rich.text import Text

from dartfx.utils import xml as ET

try:
    from pyDataverse.Croissant import Croissant  # type: ignore
except ImportError:
    try:
        from pyDataverse import Croissant  # type: ignore
    except ImportError:
        Croissant = None

try:
    from .__about__ import __version__
except ImportError:
    try:
        from dartfx.dataverse.__about__ import __version__
    except ImportError:
        __version__ = "0.5.0"

from .dataverse import (
    ServerInstallation,
    fetch_dataverse_installations,
)

os.environ["PYTHONWARNINGS"] = "ignore"
warnings.filterwarnings("ignore")


app = typer.Typer(
    name="croissant-harvest",
    help="Harvest and incrementally sync Dataverse Croissant ML records into local storage.",
    add_completion=False,
)

load_dotenv(find_dotenv(usecwd=True))

console = Console()


class HarvesterFileLogger:
    """File logger for recording execution requests and verbose activity to a timestamped log file."""

    def __init__(self, log_path: Path | None = None):
        self.log_path = log_path
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, message: str, level: str = "INFO"):
        try:
            plain_msg = Text.from_markup(message).plain
        except Exception:
            plain_msg = message

        timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        formatted = f"{timestamp} [{level}] {plain_msg}"

        if self.log_path:
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(formatted + "\n")
            except Exception:
                pass


file_logger = HarvesterFileLogger()


def sanitize_pid(identifier: str) -> str:
    """Convert DOI or Handle PID to safe directory name."""
    return re.sub(r"[^a-zA-Z0-9_\-\.]", "_", identifier)


def format_version(version: str | int | float | None) -> str:
    """Format a Dataverse version string into a clean semantic version (e.g. 'v1.3.1', 'v5.14').

    Strips git hashes, commit IDs, build metadata, or extra trailing tokens to prevent widening UI columns.
    """
    if not version:
        return "-"
    ver_str = str(version).strip()
    if not ver_str or ver_str == "-":
        return "-"
    # Match semantic version numbers like 1.3.1, 5.14, 6.0, 5.11.1
    # Handles strings like 'v1.3.1-bfb997c0ad8df94ef43fbd7d1af65be0020899', '5.14 build 892', 'v6.2'
    match = re.search(r"v?(\d+(?:\.\d+)+)", ver_str, re.IGNORECASE)
    if match:
        return f"v{match.group(1)}"
    match_single = re.search(r"v?(\d+)", ver_str, re.IGNORECASE)
    if match_single:
        return f"v{match_single.group(1)}"
    return ver_str


def get_dataset_metadata_path(server_dir: Path, pid: str, ext: str = ".croissant.json") -> tuple[Path, str]:
    """
    Get dataset directory and metadata file path inside a dedicated metadata/ folder.
    Returns (full_file_path, relative_path_str).
    """
    pid_dir_name = sanitize_pid(pid)
    metadata_dir = server_dir / pid_dir_name / "metadata"
    file_name = ext.lstrip(".")
    rel_path = f"{pid_dir_name}/metadata/{file_name}"
    return metadata_dir / file_name, rel_path


FORMAT_EXTENSIONS: dict[str, str] = {
    "croissant": ".croissant.json",
    "croissant_slim": ".croissant-slim.json",
    "croissant-slim": ".croissant-slim.json",
    "croissantslim": ".croissant-slim.json",
    "native": ".dataverse.json",
    "ddi": ".ddi-c.xml",
    "oai_ddi": ".oai-ddi.xml",
    "oai-ddi": ".oai-ddi.xml",
    "schema.org": ".schema.json",
    "schemaorg": ".schema.json",
    "datacite": ".datacite.xml",
    "oai_ore": ".ore.json",
    "oai-ore": ".ore.json",
    "oaiore": ".ore.json",
    "ore": ".ore.json",
    "dcterms": ".dcterms.xml",
    "dc": ".dcterms.xml",
    "dublin_core": ".dcterms.xml",
    "dublincore": ".dcterms.xml",
    "oai_dc": ".dcterms.xml",
    "oai-dc": ".dcterms.xml",
}


def get_format_extension(fmt: str) -> str:
    """Return static file extension for a given metadata format."""
    return FORMAT_EXTENSIONS.get(fmt.strip().lower(), f".{fmt.strip().lower()}.json")


def format_dataset_url(pid: str | None, host: str | None = None) -> str | None:
    """
    Resolve active web resource URL for a dataset PID and optional Dataverse host.

    Supports canonical DOIs (doi:10.xxx), Handles (hdl:xxx), raw DOIs (10.xxx),
    directory-style sanitized DOIs (doi_10.xxx), and direct server landing page
    URLs (https://<host>/dataset.xhtml?persistentId=<pid>).
    """
    if not pid:
        return None

    clean_pid = str(pid).strip()
    if not clean_pid or clean_pid in ("-", "Unknown", "None"):
        return None

    if clean_pid.startswith("http://") or clean_pid.startswith("https://"):
        return clean_pid

    clean_host = (
        host.replace("https://", "").replace("http://", "").strip("/")
        if host and str(host).strip() not in ("-", "Unknown", "None")
        else None
    )

    # If clean_pid ends with '(all datasets)' or is a hostname placeholder
    if clean_pid.endswith("(all datasets)"):
        server_part = clean_pid.split(" (")[0].strip()
        clean_srv = server_part.replace("https://", "").replace("http://", "").strip("/")
        return f"https://{clean_srv}" if clean_srv else (f"https://{clean_host}" if clean_host else None)

    # If clean_pid matches the host itself
    if clean_host and clean_pid.lower() == clean_host.lower():
        return f"https://{clean_host}"

    # Handle directory-style sanitized DOIs (e.g. doi_10.5683_SP3_7ZG4XV)
    if clean_pid.startswith("doi_10."):
        suffix = clean_pid[4:]
        if "_" in suffix:
            prefix, rest = suffix.split("_", 1)
            clean_pid = f"doi:{prefix}/{rest.replace('_', '/')}"

    # Prioritize direct server landing page if host is available
    if clean_host:
        if clean_pid.startswith("doi:") or clean_pid.startswith("hdl:") or clean_pid.startswith("10."):
            return f"https://{clean_host}/dataset.xhtml?persistentId={clean_pid}"

    # Fallback to global resolver
    if clean_pid.startswith("doi:"):
        return f"https://doi.org/{clean_pid[4:]}"
    elif clean_pid.startswith("hdl:"):
        return f"https://hdl.handle.net/{clean_pid[4:]}"
    elif clean_pid.startswith("10."):
        return f"https://doi.org/{clean_pid}"
    elif clean_host:
        return f"https://{clean_host}/dataset.xhtml?persistentId={clean_pid}"

    return None


DEFAULT_API_USER_AGENT: str = (
    f"dartfx-dataverse/{__version__} (DataverseClient; +https://github.com/DataArtifex/dataverse-toolkit)"
)

DEFAULT_BROWSER_USER_AGENT: str = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)

DEFAULT_REQUEST_HEADERS: dict[str, str] = {
    "User-Agent": DEFAULT_API_USER_AGENT,
    "Accept": "application/json, text/plain, */*",
}

# Runtime cache mapping host -> preferred User-Agent header
_HOST_USER_AGENT_PREFERENCE: dict[str, str] = {}


def is_waf_or_bot_challenge_response(
    status_code: int,
    text: str | None = None,
    headers: dict[str, str] | requests.structures.CaseInsensitiveDict | None = None,
) -> bool:
    """Determine whether an HTTP response is a WAF, anti-bot challenge, or PoW interstitial.

    Detects:
    - Anubis anti-bot PoW interstitial (HTML challenge, 'not a bot', 'anubis', Set-Cookie: techaro.lol-anubis-*)
    - Cloudflare WAF / Bot Management challenge (HTML challenge, 'just a moment', 'cf-chl-bypass')
    - AWS WAF / Imperva / Akamai challenge pages
    """
    if status_code in (403, 429, 202):
        if not text:
            return True
        t_low = text.lower()
        if any(
            k in t_low
            for k in (
                "cloudflare",
                "challenge",
                "bot protection",
                "anubis",
                "security check",
                "captcha",
                "ddos-guard",
                "access denied",
                "just a moment",
            )
        ):
            return True

    if text:
        t_low = text.lower()
        if "<html" in t_low and any(
            k in t_low
            for k in (
                "making sure you're not a bot",
                "not a bot",
                "anubis",
                "techaro.lol",
                "cloudflare",
                "just a moment...",
                "security challenge",
            )
        ):
            return True

    if headers:
        cookie_header = str(headers.get("Set-Cookie", "")).lower()
        if "techaro.lol-anubis" in cookie_header:
            return True

    return False


def smart_request(
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int | float = 20,
    session: requests.Session | None = None,
    **kwargs: Any,
) -> requests.Response:
    """Execute an HTTP request with adaptive User-Agent failover between API and Browser profiles.

    If an explicit User-Agent is set via environment variable (DATAVERSE_USER_AGENT /
    DARTFX_DATAVERSE_USER_AGENT), that custom User-Agent is always prioritized.

    Otherwise:
    - Starts with either the cached preferred UA for this host, or DEFAULT_API_USER_AGENT.
    - If the server responds with a WAF, anti-bot challenge (Anubis, Cloudflare, etc.), or 403 HTML,
      retries automatically with the alternative profile (API <-> Browser).
    - Caches the working profile per hostname for subsequent calls.
    """
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc.split(":")[0].strip().lower()

    custom_ua = os.environ.get("DATAVERSE_USER_AGENT") or os.environ.get("DARTFX_DATAVERSE_USER_AGENT")
    req_headers = dict(headers or {})

    # If the user explicitly provided a custom UA via env, honor it directly
    if custom_ua and custom_ua.strip():
        req_headers["User-Agent"] = custom_ua.strip()
        client = session or requests
        return client.request(method, url, headers=req_headers, timeout=timeout, **kwargs)

    # Determine initial UA (check host preference cache or default to API UA)
    current_ua = _HOST_USER_AGENT_PREFERENCE.get(host) or req_headers.get("User-Agent") or DEFAULT_API_USER_AGENT
    req_headers["User-Agent"] = current_ua

    client = session or requests
    if method.lower() == "get" and hasattr(client, "get"):
        response = client.get(url, headers=req_headers, timeout=timeout, **kwargs)
    elif hasattr(client, "request"):
        response = client.request(method, url, headers=req_headers, timeout=timeout, **kwargs)
    else:
        response = requests.request(method, url, headers=req_headers, timeout=timeout, **kwargs)

    # Check if this response triggered a WAF / Bot challenge
    resp_text = getattr(response, "text", "") or ""
    resp_headers = getattr(response, "headers", {}) or {}
    resp_status = getattr(response, "status_code", 200)

    if is_waf_or_bot_challenge_response(resp_status, resp_text, resp_headers):
        # Choose the alternative UA
        alt_ua = (
            DEFAULT_API_USER_AGENT
            if current_ua == DEFAULT_BROWSER_USER_AGENT or current_ua.startswith("Mozilla/")
            else DEFAULT_BROWSER_USER_AGENT
        )

        alt_headers = dict(req_headers)
        alt_headers["User-Agent"] = alt_ua

        try:
            if method.lower() == "get" and hasattr(client, "get"):
                alt_response = client.get(url, headers=alt_headers, timeout=timeout, **kwargs)
            elif hasattr(client, "request"):
                alt_response = client.request(method, url, headers=alt_headers, timeout=timeout, **kwargs)
            else:
                alt_response = requests.request(method, url, headers=alt_headers, timeout=timeout, **kwargs)
            alt_text = getattr(alt_response, "text", "") or ""
            alt_headers_resp = getattr(alt_response, "headers", {}) or {}
            alt_status = getattr(alt_response, "status_code", 200)
            if not is_waf_or_bot_challenge_response(alt_status, alt_text, alt_headers_resp):
                # The fallback succeeded! Cache this preference for the host
                if host:
                    _HOST_USER_AGENT_PREFERENCE[host] = alt_ua
                return alt_response
        except Exception:
            pass

    # If successful and no preference yet, cache current UA
    if host and resp_status == 200 and not is_waf_or_bot_challenge_response(resp_status, resp_text, resp_headers):
        if host not in _HOST_USER_AGENT_PREFERENCE:
            _HOST_USER_AGENT_PREFERENCE[host] = current_ua

    return response


def get_repository_root_from_env() -> Path | None:
    """Resolve repository storage root directory from recognized environment variables.

    Checks in order:
    1. DARTFX_DATAVERSE_REPOSITORY_ROOT
    2. DARTFX_DATAVERSE_REPOSITORY
    3. DATAVERSE_REPOSITORY
    """
    for var in (
        "DARTFX_DATAVERSE_REPOSITORY_ROOT",
        "DARTFX_DATAVERSE_REPOSITORY",
        "DATAVERSE_REPOSITORY",
    ):
        val = os.environ.get(var)
        if val and val.strip():
            return Path(val.strip())
    return None


def resolve_server_token(
    host: str | None = None,
    repo_root: Path | None = None,
    explicit_token: str | None = None,
) -> str | None:
    """
    Resolve API token for a Dataverse server by searching in order:
    1. Explicitly supplied CLI token (--api-token / -k)
    2. Server-specific directory token file (<repo_root>/<host>/.api_token or ./<host>/.api_token)
    3. Central repository root tokens mapping (<repo_root>/.dataverse_tokens.json)
    4. Current working directory tokens (.dataverse_tokens.json or .tokens.json)
    5. Server-specific environment variable (e.g. DATAVERSE_API_TOKEN_DATAVERSE_UNC_EDU)
    6. Global environment variable (DATAVERSE_API_TOKEN or DATAVERSE_KEY)
    """
    if explicit_token and explicit_token.strip():
        return explicit_token.strip()

    if not host:
        return os.environ.get("DATAVERSE_API_TOKEN") or os.environ.get("DATAVERSE_KEY")

    clean_host = host.replace("https://", "").replace("http://", "").strip("/")

    # 1. Check server-specific directory (.api_token)
    search_dirs = []
    if repo_root:
        search_dirs.append(repo_root)
    env_repo = get_repository_root_from_env()
    if env_repo:
        search_dirs.append(env_repo)
    search_dirs.append(Path.cwd())
    for d in search_dirs:
        if d:
            stf = Path(d) / clean_host / ".api_token"
            if stf.exists():
                try:
                    t = stf.read_text("utf-8").strip()
                    if t:
                        return t
                except Exception:
                    pass

    # 2. Check central .dataverse_tokens.json / .tokens.json
    for d in search_dirs:
        if d:
            for token_filename in [".dataverse_tokens.json", ".tokens.json"]:
                ctf = Path(d) / token_filename
                if ctf.exists():
                    try:
                        m = json.loads(ctf.read_text("utf-8"))
                        if isinstance(m, dict):
                            for k, v in m.items():
                                k_clean = k.replace("https://", "").replace("http://", "").strip("/")
                                if k_clean.lower() == clean_host.lower() and v:
                                    return str(v).strip()
                    except Exception:
                        pass

    # 3. Server-specific environment variable (e.g. DATAVERSE_API_TOKEN_DATAVERSE_UNC_EDU)
    clean_env_name = re.sub(r"[^A-Za-z0-9]", "_", clean_host).upper()
    env_server_key = f"DATAVERSE_API_TOKEN_{clean_env_name}"
    if os.environ.get(env_server_key):
        return os.environ[env_server_key].strip()

    # 4. Global environment variable
    if os.environ.get("DATAVERSE_API_TOKEN"):
        return os.environ["DATAVERSE_API_TOKEN"].strip()
    if os.environ.get("DATAVERSE_KEY"):
        return os.environ["DATAVERSE_KEY"].strip()

    return None


def save_server_token(host: str, token: str, repo_root: Path | None = None) -> None:
    """Save an API token for a server to both its server directory (.api_token) and central .dataverse_tokens.json."""
    clean_host = host.replace("https://", "").replace("http://", "").strip("/")
    clean_token = token.strip()
    if not clean_token:
        return

    # 1. Save to central .dataverse_tokens.json in repo_root (or current dir)
    central_dir = repo_root if repo_root else Path.cwd()
    central_file = central_dir / ".dataverse_tokens.json"
    tokens_map = {}
    if central_file.exists():
        try:
            tokens_map = json.loads(central_file.read_text("utf-8"))
        except Exception:
            tokens_map = {}
    tokens_map[clean_host] = clean_token
    try:
        central_file.write_text(json.dumps(tokens_map, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass

    # 2. Save to server-specific directory (.api_token) if server_dir exists
    if repo_root:
        server_dir = repo_root / clean_host
        if server_dir.exists():
            token_file = server_dir / ".api_token"
            try:
                token_file.write_text(clean_token + "\n", encoding="utf-8")
            except Exception:
                pass


def get_request_headers(
    host: str | None = None,
    api_token: str | None = None,
    repo_root: Path | None = None,
) -> dict[str, str]:
    """Return standard headers with browser User-Agent and resolved Dataverse API key."""
    headers = dict(DEFAULT_REQUEST_HEADERS)
    custom_ua = os.environ.get("DATAVERSE_USER_AGENT") or os.environ.get("DARTFX_DATAVERSE_USER_AGENT")
    if custom_ua:
        headers["User-Agent"] = custom_ua.strip()
    resolved_token = resolve_server_token(host, repo_root=repo_root, explicit_token=api_token)
    if resolved_token:
        headers["X-Dataverse-key"] = resolved_token.strip()
    return headers


def parse_date_to_iso(date_str: str) -> str:
    """Convert various date formats (YYYY-MM-DD, 7d, 30d) into ISO format or Solr format."""
    date_str = date_str.strip().lower()
    now = datetime.now(UTC)

    if date_str.endswith("d") and date_str[:-1].isdigit():
        days = int(date_str[:-1])
        start_date = now - timedelta(days=days)
        return start_date.strftime("%Y-%m-%d")

    # If YYYY-MM-DD
    if re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
        return date_str

    # If already full ISO
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return date_str


def fetch_raw_installations() -> list[dict]:
    """Fetch raw installations list from remote registry endpoints."""
    installations = fetch_dataverse_installations()
    return [inst.model_dump(exclude_none=True) for inst in installations]


def get_global_installations(
    target_server: str | None = None, country_filter: str | None = None
) -> list[dict[str, str]]:
    """Fetch global Dataverse installations registry and apply server/country filters."""
    console.print("[bold blue]Fetching global Dataverse installations registry...[/bold blue]")
    installations = fetch_dataverse_installations(
        target_server=target_server,
        country=country_filter,
        fallback_unlisted=True,
    )
    return [
        {
            "hostname": inst.clean_hostname,
            "name": inst.name or inst.clean_hostname,
            "country": inst.country or "Global",
            "country_code": inst.country_code or "-",
        }
        for inst in installations
    ]


def normalize_doi(doi_str: str) -> str:
    """Normalize DOI input, converting directory-style underscores back to slashes if needed."""
    raw = doi_str.strip()
    if raw.lower().startswith("doi_"):
        raw = "doi:" + raw[4:]
    elif not raw.lower().startswith("doi:") and not raw.lower().startswith("hdl:"):
        raw = "doi:" + raw

    # Replace directory-style underscores after 10.xxxx with slashes
    if "10." in raw and "_" in raw:
        prefix, rest = raw.split("10.", 1)
        raw = f"{prefix}10.{rest.replace('_', '/')}"

    return raw


FORMAT_EXPORTER_REQUIREMENTS: dict[str, list[str]] = {
    "croissant": ["croissant"],
    "croissant_slim": ["croissantslim", "croissant_slim"],
    "native": [],
    "ddi": ["ddi"],
    "oai_ddi": ["oai_ddi"],
    "schema.org": ["schema.org"],
    "datacite": ["oai_datacite", "datacite"],
    "oai_ore": ["oai_ore"],
    "dcterms": ["dcterms", "oai_dc"],
}


def fetch_server_export_formats(
    host: str,
    verbose: bool = False,
    api_token: str | None = None,
    repo_root: Path | None = None,
    timeout: int = 10,
) -> set[str] | None:
    """
    Query Dataverse /api/info/exportFormats to discover installed exporter plugins.
    Returns a set of lowercase exporter identifiers, or None if endpoint is unavailable.
    """
    base_host = f"https://{host}" if not host.startswith("http") else host
    url = f"{base_host}/api/info/exportFormats"
    headers = get_request_headers(host=host, api_token=api_token, repo_root=repo_root)

    try:
        r = smart_request("get", url, headers=headers, timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict) and data.get("status") == "OK":
                raw_formats = data.get("data", {})
                if isinstance(raw_formats, dict):
                    exporters = {str(k).strip().lower() for k in raw_formats.keys()}
                    if verbose:
                        console.print(
                            f"[dim]  [API] Discovered export formats on {host}: {', '.join(sorted(exporters))}[/dim]"
                        )
                    return exporters
        elif r.status_code in (404, 501):
            if verbose:
                console.print(
                    f"[dim]  [API] /api/info/exportFormats not available on {host} (HTTP {r.status_code})[/dim]"
                )
    except Exception as e:
        if verbose:
            console.print(f"[dim]  [API] Failed probing export formats on {host}: {e}[/dim]")

    return None


def is_format_supported_on_server(fmt: str, server_exporters: set[str] | None) -> bool:
    """
    Check if a metadata format is supported based on server's /api/info/exportFormats response.
    Returns True if format is supported, or if server capabilities are unknown (fallback to runtime).
    """
    fmt_clean = fmt.strip().lower()
    if server_exporters is None:
        return True

    reqs = FORMAT_EXPORTER_REQUIREMENTS.get(fmt_clean, [fmt_clean])
    if not reqs:  # e.g. native JSON
        return True

    # For croissant, if server lacks exporter but pyDataverse is available, Croissant can be built dynamically
    if fmt_clean == "croissant" and Croissant is not None:
        return True

    return any(req.lower() in server_exporters for req in reqs)


def is_format_unsupported_error(err_msg: str | None) -> bool:
    """Determine if an error indicates that a metadata format exporter is completely unavailable on the server."""
    if not err_msg:
        return False
    msg_low = err_msg.lower()
    # 403 Forbidden, 401 Unauthorized, or dataset-specific validation errors
    # should NOT mark the format as globally unsupported on the server
    if any(k in msg_low for k in ("403", "forbidden", "401", "unauthorized", "validation", "mandatory")):
        return False
    return any(
        k in msg_low
        for k in (
            "not supported on server",
            "not supported",
            "module not found",
            "exporter not found",
            "unsupported format",
            "http 404",
            "http 501",
        )
    )


def is_non_recoverable_error(err_msg: str | None) -> bool:
    """Determine if an error is non-recoverable (validation failure, 4xx/5xx HTTP codes, export failed)."""
    if not err_msg:
        return False
    msg_low = err_msg.lower()

    # Format validation errors (pyDataverse Croissant exceptions, XML/JSON parse errors)
    if any(
        k in msg_low
        for k in [
            "croissant exception",
            "validation",
            "mandatory",
            "parseerror",
            "syntaxerror",
            "unsupported format",
            "empty metadata response",
            "export failed",
        ]
    ):
        return True

    # Deterministic HTTP response codes
    if any(
        code in msg_low
        for code in [
            "http 404",
            "http 400",
            "http 401",
            "http 403",
            "http 410",
            "http 422",
            "http 501",
            "forbidden",
            "unauthorized",
        ]
    ):
        return True

    return False


def _extract_http_error_reason(r: requests.Response) -> str:
    """Extract informative error reason from HTTP response."""
    try:
        data = r.json()
        if isinstance(data, dict) and "message" in data and data["message"]:
            return f"HTTP {r.status_code}: {data['message']}"
    except Exception:
        pass
    if r.status_code == 403:
        return "HTTP 403: Forbidden"
    if r.status_code == 404:
        return "HTTP 404: Not Found"
    return f"HTTP {r.status_code}"


def classify_harvest_error(reason: str | None) -> str:
    """
    Categorize an error message string into a standardized, descriptive error category.
    """
    if not reason:
        return "Unknown Error"
    r_low = reason.lower()

    # 1. Croissant Validation Errors
    if "croissant" in r_low or "mlcroissant" in r_low:
        if any(k in r_low for k in ["md5", "sha256", "fileobject"]):
            return "Croissant Validation: Missing Checksum (md5/sha256)"
        if "mandatory" in r_low or "required" in r_low:
            return "Croissant Validation: Missing Mandatory Field"
        if any(k in r_low for k in ["validation", "schema", "syntax", "parse", "exception"]):
            return "Croissant Validation: Schema Incompatibility"

    # 2. Exporter Not Supported / Missing on Server
    if any(k in r_low for k in ["not supported", "exporter not found", "module not found", "unsupported format"]):
        return "Exporter Not Supported on Server"

    # 3. Dataverse Server Export Failure (Internal Error / Exporter Crash / Missing Plugin)
    if any(k in r_low for k in ["export failed", "export error", "exportexception", "failed to export"]):
        return "Dataverse Server Export Failure"

    # 4. Authentication / Token Required
    if "401" in r_low or "searchapirequirestoken" in r_low or "unauthorized" in r_low:
        return "HTTP 401: Authentication Required (API Token)"

    # 5. Access Restricted / Permission Denied (Dataset Level)
    if any(
        k in r_low
        for k in [
            "restricted",
            "not permitted",
            "guest is not permitted",
            "permission denied",
            "requires authentication",
        ]
    ):
        return "HTTP 403: Restricted Dataset (Authentication Required)"

    # 6. Bot Protection / WAF (Cloudflare, AWS WAF, Akamai, Anubis, Captcha)
    if any(
        k in r_low
        for k in [
            "cloudflare",
            "bot protection",
            "waf",
            "captcha",
            "ddos-guard",
            "incapsula",
            "anubis",
        ]
    ):
        return "HTTP 403: Forbidden / Bot Protection (WAF)"

    # 7. Generic HTTP 403 Forbidden
    if "403" in r_low or "forbidden" in r_low:
        return "HTTP 403: Forbidden"

    # 8. HTTP 404 / 410 (Not Found / Deaccessioned)
    if "404" in r_low or "not found" in r_low or "could not be found" in r_low:
        return "HTTP 404: Dataset / Exporter Not Found"
    if "410" in r_low or "deaccessioned" in r_low or "gone" in r_low:
        return "HTTP 410: Dataset Deaccessioned"

    # 9. HTTP 422 Unprocessable Entity
    if "422" in r_low or "unprocessable" in r_low:
        return "HTTP 422: Unprocessable Entity"

    # 10. HTTP 5xx Server Errors
    if any(
        k in r_low
        for k in [
            "500",
            "502",
            "503",
            "504",
            "internal server error",
            "bad gateway",
            "service unavailable",
            "gateway timeout",
        ]
    ):
        return "HTTP 5xx: Server / Upstream Error"

    # 11. Network Errors
    if any(k in r_low for k in ["timeout", "timed out", "connecttimeout", "readtimeout"]):
        return "Network: Request Timeout"

    if any(
        k in r_low
        for k in [
            "connection refused",
            "connection error",
            "max retries exceeded",
            "newconnectionerror",
            "failed to establish a new connection",
        ]
    ):
        return "Network: Connection Failure"

    # 12. Parse Errors (XML / JSON)
    if any(
        k in r_low
        for k in [
            "parseerror",
            "jsondecodeerror",
            "syntaxerror",
            "xml.etree",
            "invalid xml",
            "invalid json",
            "empty metadata response",
        ]
    ):
        return "Parse Error: Malformed XML / JSON"

    # 13. SSL / TLS Certificate Diagnostics
    if "ssl" in r_low or "certificate" in r_low:
        if (
            "unable to get local issuer certificate" in r_low
            or "unable to verify the first certificate" in r_low
            or "missing intermediate" in r_low
            or "incomplete chain" in r_low
        ):
            return "Network: SSL Incomplete Chain (Missing Intermediate CA)"
        if "expired" in r_low:
            return "Network: SSL Certificate Expired"
        if "hostname" in r_low and ("mismatch" in r_low or "doesn't match" in r_low):
            return "Network: SSL Hostname Mismatch"
        if "self-signed" in r_low or "self signed" in r_low:
            return "Network: SSL Self-Signed Certificate"
        return "Network: SSL / TLS Certificate Error"

    return "Other Error"


def analyze_harvest_errors(
    repo_dir: Path | str | None = None,
    server: str | None = None,
) -> dict[str, Any]:
    """
    Scan repository storage directories for .manifest.json files and aggregate error statistics.

    Args:
        repo_dir: Path to the harvested repository root directory or a specific server directory.
                  If None, checks recognized environment variables (DARTFX_DATAVERSE_REPOSITORY_ROOT,
                  DARTFX_DATAVERSE_REPOSITORY, DATAVERSE_REPOSITORY) or current directory.
        server: Optional server hostname filter (or 'ALL').

    Returns:
        Structured dictionary containing:
        - total_errors: Total number of failed record attempts
        - total_datasets: Number of distinct datasets affected
        - servers_with_errors: Number of server repositories with recorded errors
        - by_type: dict mapping error type to count
        - by_format: dict mapping metadata format to count
        - by_server: dict mapping server hostname to count
        - matrix: dict mapping error type to {format: count}
        - records: list of individual error dicts with details
    """
    if repo_dir is None:
        env_dir = get_repository_root_from_env()
        base_path = env_dir.resolve() if env_dir else Path.cwd()
    else:
        base_path = Path(repo_dir).resolve()

    manifest_files: list[Path] = []
    if base_path.is_file() and base_path.name == ".manifest.json":
        manifest_files = [base_path]
    elif base_path.is_dir():
        if (base_path / ".manifest.json").exists():
            manifest_files = [base_path / ".manifest.json"]
        else:
            manifest_files = sorted(base_path.glob("*/.manifest.json"))
            if not manifest_files:
                manifest_files = sorted(base_path.rglob(".manifest.json"))

    by_type: dict[str, int] = {}
    by_format: dict[str, int] = {}
    by_server: dict[str, int] = {}
    matrix: dict[str, dict[str, int]] = {}
    records: list[dict[str, Any]] = []
    affected_pids: set[str] = set()
    servers_found: set[str] = set()

    for m_path in manifest_files:
        try:
            with open(m_path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue

        srv_name = data.get("server") or m_path.parent.name
        if server and server.upper() != "ALL" and srv_name.lower() != server.lower():
            continue

        errors_dict = data.get("errors", {})
        if not errors_dict:
            continue

        servers_found.add(srv_name)
        for key, err_info in errors_dict.items():
            pid = err_info.get("global_id") or key.split("::")[0]
            fmt = err_info.get("format") or (key.split("::")[1] if "::" in key else "-")
            reason = err_info.get("reason", "")
            failed_at = err_info.get("failed_at", "")
            non_rec = err_info.get("non_recoverable", False)

            err_type = classify_harvest_error(reason)

            by_type[err_type] = by_type.get(err_type, 0) + 1
            by_format[fmt] = by_format.get(fmt, 0) + 1
            by_server[srv_name] = by_server.get(srv_name, 0) + 1

            if err_type not in matrix:
                matrix[err_type] = {}
            matrix[err_type][fmt] = matrix[err_type].get(fmt, 0) + 1

            url = format_dataset_url(pid, host=srv_name)
            affected_pids.add(pid)
            records.append(
                {
                    "server": srv_name,
                    "key": key,
                    "pid": pid,
                    "url": url,
                    "format": fmt,
                    "error_type": err_type,
                    "reason": reason,
                    "failed_at": failed_at,
                    "non_recoverable": non_rec,
                }
            )

    sorted_by_type = dict(sorted(by_type.items(), key=lambda item: item[1], reverse=True))
    sorted_by_format = dict(sorted(by_format.items(), key=lambda item: item[1], reverse=True))
    sorted_by_server = dict(sorted(by_server.items(), key=lambda item: item[1], reverse=True))

    return {
        "total_errors": len(records),
        "total_datasets": len(affected_pids),
        "servers_with_errors": len(servers_found),
        "by_type": sorted_by_type,
        "by_format": sorted_by_format,
        "by_server": sorted_by_server,
        "matrix": matrix,
        "records": records,
    }


def render_harvest_errors(
    analysis: dict[str, Any],
    by_format: bool = False,
    by_server: bool = False,
    details: bool = False,
    console_out: Console | None = None,
) -> None:
    """Render Rich visual reports of harvest errors."""
    out = console_out or console
    total = analysis.get("total_errors", 0)

    if total == 0:
        out.print(
            Panel(
                "[bold green]✓ No harvest errors recorded in repository manifests![/bold green]",
                border_style="green",
            )
        )
        return

    # Summary Panel
    out.print(
        Panel(
            f"[bold]Total Recorded Errors:[/] [bold red]{total}[/] | "
            f"[bold]Affected Datasets:[/] [cyan]{analysis.get('total_datasets', 0)}[/] | "
            f"[bold]Servers with Errors:[/] [magenta]{analysis.get('servers_with_errors', 0)}[/]",
            title="[bold red]Harvest Error Analysis Summary[/bold red]",
            border_style="red",
        )
    )

    if by_format:
        # Error Type by Format Matrix Table
        all_fmts = sorted(analysis.get("by_format", {}).keys())
        matrix_table = Table(
            title="Harvest Errors: Breakdown by Error Type & Format",
            header_style="bold magenta",
            show_header=True,
        )
        matrix_table.add_column("Error Category / Type", style="cyan", no_wrap=False)
        for fmt_name in all_fmts:
            matrix_table.add_column(fmt_name.capitalize(), justify="right", style="yellow")
        matrix_table.add_column("Total", justify="right", style="bold red")

        matrix = analysis.get("matrix", {})
        for err_type, count in analysis.get("by_type", {}).items():
            row_cells = [err_type]
            for fmt_name in all_fmts:
                c = matrix.get(err_type, {}).get(fmt_name, 0)
                row_cells.append(str(c) if c > 0 else "[dim]-[/dim]")
            row_cells.append(str(count))
            matrix_table.add_row(*row_cells)

        out.print(matrix_table)

    elif by_server:
        # Breakdown by Server Table
        srv_table = Table(
            title="Harvest Errors: Breakdown by Server",
            header_style="bold cyan",
            show_header=True,
        )
        srv_table.add_column("Server Hostname", style="cyan")
        srv_table.add_column("Error Count", justify="right", style="bold red")
        srv_table.add_column("% of Total", justify="right", style="yellow")

        for srv, count in analysis.get("by_server", {}).items():
            pct = f"{(count / total) * 100:.1f}%" if total > 0 else "0%"
            srv_table.add_row(srv, str(count), pct)

        out.print(srv_table)

    else:
        # Standard Error Type Count Table
        type_table = Table(
            title="Harvest Errors: Count per Error Type",
            header_style="bold red",
            show_header=True,
        )
        type_table.add_column("Error Category / Type", style="cyan", no_wrap=False)
        type_table.add_column("Count", justify="right", style="bold red")
        type_table.add_column("% of Total", justify="right", style="yellow")

        for err_type, count in analysis.get("by_type", {}).items():
            pct = f"{(count / total) * 100:.1f}%" if total > 0 else "0%"
            type_table.add_row(err_type, str(count), pct)

        out.print(type_table)

    if details:
        # Detailed Records Table
        records = analysis.get("records", [])
        rec_table = Table(
            title=f"Detailed Error Records ({len(records)} Items)",
            header_style="bold yellow",
            show_header=True,
        )
        rec_table.add_column("Server", style="dim", no_wrap=True)
        rec_table.add_column("Dataset PID", style="cyan", no_wrap=True)
        rec_table.add_column("Format", style="yellow", justify="center", no_wrap=True)
        rec_table.add_column("Error Category", style="magenta")
        rec_table.add_column("Reason / Snippet", style="red", no_wrap=False)

        for rec in records:
            reason = rec.get("reason", "")
            if len(reason) > 90:
                reason = reason[:87] + "..."
            srv = rec.get("server", "-")
            pid = rec.get("pid", "-")
            url = rec.get("url") or format_dataset_url(pid, host=srv)

            clean_srv = srv.replace("https://", "").replace("http://", "").strip("/") if srv else ""
            srv_display = f"[link=https://{clean_srv}]{clean_srv}[/link]" if clean_srv and clean_srv != "-" else srv
            pid_display = f"[link={url}]{pid}[/link]" if url and pid != "-" else pid

            rec_table.add_row(
                srv_display,
                pid_display,
                rec.get("format", "-"),
                rec.get("error_type", "-"),
                reason,
            )

        out.print(rec_table)


def find_registry_suggestions(
    target: str, raw_installations: list[dict] | list[ServerInstallation]
) -> list[dict[str, str]]:
    """Find close matches or substring suggestions in the installations registry."""
    clean = target.lower().replace("https://", "").replace("http://", "").strip("/")
    suggestions = []

    # Extract distinct non-generic keywords from target (skip 'dataverse', 'data', 'datasets', 'lib', 'library')
    generic_words = {
        "dataverse",
        "data",
        "dataset",
        "datasets",
        "lib",
        "library",
        "open",
        "repo",
        "repository",
        "org",
        "edu",
        "gov",
        "com",
        "net",
        "nl",
        "ca",
        "us",
        "fr",
        "de",
    }
    parts = [p for p in re.split(r"[^a-z0-9]", clean) if len(p) >= 3 and p not in generic_words]
    root_name = parts[0] if parts else ""

    for inst in raw_installations:
        if isinstance(inst, ServerInstallation):
            host = (inst.clean_hostname or "").lower()
            name = (inst.name or "").lower()
            country = inst.country or "Global"
            disp_name = inst.name or ""
            disp_host = inst.clean_hostname
        elif isinstance(inst, dict):
            host = (
                (inst.get("hostname") or inst.get("host") or inst.get("url", ""))
                .lower()
                .replace("https://", "")
                .replace("http://", "")
                .strip("/")
            )
            name = (inst.get("name") or "").lower()
            country = inst.get("country") or "Global"
            disp_name = inst.get("name") or ""
            disp_host = host
        else:
            continue

        if not host:
            continue

        matches = False
        if root_name and (root_name in host or root_name in name):
            matches = True
        elif len(clean) >= 5 and (clean in host or host in clean):
            matches = True

        if matches:
            entry = {
                "hostname": disp_host,
                "name": disp_name,
                "country": country,
            }
            if entry not in suggestions:
                suggestions.append(entry)
    return suggestions


def format_response_latency(
    latency: float | int | None,
    is_online: bool = True,
    requires_token: bool = False,
    is_error: bool = False,
) -> str:
    """Format response latency with a color-coded performance or status badge."""
    if latency is None:
        return "-"
    lat = float(latency)
    if is_error or not is_online:
        return f"[dim red]❌ {lat:.1f}s[/dim red]"
    if requires_token:
        return f"[yellow]🔒 {lat:.1f}s[/yellow]"

    # Online performance tiers
    if lat < 3.0:
        return f"[bold green]🟢⚡ {lat:.1f}s[/bold green]"
    elif lat <= 8.0:
        return f"[green]🟢 {lat:.1f}s[/green]"
    elif lat <= 15.0:
        return f"[yellow]🟡 {lat:.1f}s[/yellow]"
    else:
        return f"[bold red]🔴 {lat:.1f}s[/bold red]"


def classify_server_availability(
    status: str,
    is_dataverse: bool = False,
    error: str | None = None,
    requires_token: bool = False,
) -> str:
    """Classify a server into tri-state availability: 'accessible', 'restricted', or 'offline'.

    - 'accessible': Operational Dataverse catalog responding to queries or with cached catalog stats.
    - 'restricted': Online but requires authentication (401/403) or token.
    - 'offline': Unreachable, hard connection error, SSL failure, or non-Dataverse service.
    """
    clean_status = (status or "").lower()
    clean_error = (error or "").lower()

    # 1. Check for restricted / auth required
    if requires_token or "auth" in clean_status or "401" in clean_status or "403" in clean_status:
        return "restricted"
    if "restricted" in clean_status or "forbidden" in clean_status:
        return "restricted"
    if clean_error and any(
        x in clean_error for x in ["auth required", "401", "403", "forbidden", "token required", "restricted"]
    ):
        return "restricted"

    # 2. Check for fully accessible operational Dataverse catalog
    if is_dataverse and not clean_error:
        return "accessible"

    if is_dataverse and any(s in clean_status for s in ["online", "cached", "http (ssl failed)"]):
        return "accessible"

    # 3. Otherwise, server is offline, non-Dataverse, retired, or hard error
    return "offline"


def get_ca_bundle_for_host(host: str, cache_dir: Path | None = None) -> str | None:
    """Return path to cached intermediate CA bundle for host if available.

    Args:
        host: Hostname or domain of the server.
        cache_dir: Optional custom directory where CA bundles are cached.

    Returns:
        str | None: String path to the bundle file, or None if not cached.
    """
    clean_host = host.split(":")[0].strip()
    target_cache = cache_dir or (Path.home() / ".cache" / "dartfx" / "dataverse" / "ca_bundles")
    bundle_path = target_cache / f"{clean_host}.pem"
    if bundle_path.exists() and bundle_path.stat().st_size > 0:
        return str(bundle_path)
    return None


def resolve_aia_intermediate_ca(
    host: str,
    port: int = 443,
    timeout: int = 5,
    cache_dir: Path | None = None,
) -> Path | None:
    """Attempt Authority Information Access (AIA) intermediate CA certificate fetching.

    When a server provides an incomplete TLS certificate chain (missing intermediate CA certificate),
    standard TLS libraries fail with SSLCertVerificationError ('unable to get local issuer certificate').
    This function connects to the server with verify_mode=CERT_NONE to inspect the leaf certificate's
    DER payload, extracts the Authority Information Access (AIA) CA Issuers URI, downloads the missing
    intermediate certificate(s), and returns the path to a combined PEM CA bundle (certifi + intermediate).

    Returns:
        Path | None: Path to the combined CA bundle file if successfully created, or None if unavailable.
    """
    clean_host = host.split(":")[0].strip()
    target_cache = cache_dir or (Path.home() / ".cache" / "dartfx" / "dataverse" / "ca_bundles")
    bundle_path = target_cache / f"{clean_host}.pem"

    if bundle_path.exists() and bundle_path.stat().st_size > 0:
        return bundle_path

    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE

        with socket.create_connection((clean_host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=clean_host) as ssock:
                der_cert = ssock.getpeercert(binary_form=True)

        if not der_cert:
            return None

        # Extract AIA CA Issuers HTTP URLs (ending in .crt or .cer) from DER
        matches = re.findall(rb"https?://[^\x00-\x20\x7f-\xff]+\.(?:crt|cer)", der_cert)
        if not matches:
            return None

        import certifi

        with open(certifi.where(), encoding="utf-8") as f:
            augmented_bundle = f.read()

        urls_to_fetch = [m.decode("ascii", errors="ignore") for m in matches]
        seen_urls = set(urls_to_fetch)
        fetched_pems: list[str] = []

        while urls_to_fetch:
            url = urls_to_fetch.pop(0)
            try:
                r = requests.get(url, timeout=timeout)
                if r.status_code == 200 and r.content:
                    content = r.content
                    if b"-----BEGIN CERTIFICATE-----" in content:
                        pem_cert = content.decode("utf-8", errors="ignore")
                    else:
                        pem_cert = ssl.DER_cert_to_PEM_cert(content)
                    fetched_pems.append(pem_cert)

                    # Look for parent intermediate AIA URLs within the intermediate DER
                    parent_matches = re.findall(rb"https?://[^\x00-\x20\x7f-\xff]+\.(?:crt|cer)", content)
                    for pm in parent_matches:
                        purl = pm.decode("ascii", errors="ignore")
                        if purl not in seen_urls:
                            seen_urls.add(purl)
                            urls_to_fetch.append(purl)
            except Exception:
                continue

        if not fetched_pems:
            return None

        augmented_bundle = f"{augmented_bundle}\n" + "\n".join(fetched_pems)
        target_cache.mkdir(parents=True, exist_ok=True)
        bundle_path.write_text(augmented_bundle, encoding="utf-8")
        return bundle_path

    except Exception:
        return None


def _probe_dataverse_url(
    base_url: str,
    _clean_host: str,
    headers: dict[str, str],
    timeout: int,
    encoded_query: str,
    verify: str | bool | None = None,
) -> dict[str, Any]:
    """Probe a Dataverse endpoint for dataset count, version, and server responsiveness."""
    extra_kwargs: dict[str, Any] = {"verify": verify} if verify is not None else {}
    stats: dict[str, Any] = {
        "datasets": 0,
        "files": 0,
        "tabular_files": 0,
        "is_dataverse": False,
        "requires_token": False,
        "error": None,
        "version": None,
        "is_ssl_error": False,
        "raw_ssl_error": None,
    }

    try:
        r_ds = smart_request(
            "get",
            f"{base_url}/api/search?q={encoded_query}&type=dataset&per_page=1",
            headers=headers,
            timeout=timeout,
            **extra_kwargs,
        )
        if r_ds.status_code == 200:
            try:
                data = r_ds.json()
                if isinstance(data, dict) and data.get("status") == "OK" and "data" in data:
                    stats["is_dataverse"] = True
                    stats["datasets"] = data.get("data", {}).get("total_count", 0)
                    try:
                        r_ver = smart_request(
                            "get",
                            f"{base_url}/api/info/version",
                            headers=headers,
                            timeout=min(timeout, 5),
                            **extra_kwargs,
                        )
                        if r_ver.status_code == 200:
                            vdata = r_ver.json()
                            if isinstance(vdata, dict) and vdata.get("status") == "OK":
                                stats["version"] = vdata.get("data", {}).get("version")
                    except Exception:
                        pass
                else:
                    stats["error"] = "Not a Dataverse server (invalid API response)"
                    return stats
            except Exception:
                text_low = r_ds.text.lower()
                if (
                    "security check" in text_low
                    or "not a bot" in text_low
                    or "cloudflare" in text_low
                    or "challenge" in text_low
                    or "anubis" in text_low
                ):
                    stats["error"] = "WAF / Bot Protection Interstitial"
                else:
                    stats["error"] = "Not a Dataverse server (HTML response)"
                return stats
        elif r_ds.status_code == 401:
            try:
                r_ver = smart_request(
                    "get",
                    f"{base_url}/api/info/version",
                    headers=headers,
                    timeout=timeout,
                    **extra_kwargs,
                )
                if r_ver.status_code == 200 and r_ver.json().get("status") == "OK":
                    stats["is_dataverse"] = True
                    stats["requires_token"] = True
                    ver = r_ver.json().get("data", {}).get("version", "")
                    stats["version"] = ver
                    stats["error"] = "Requires Token (pass -k/--api-token)"
                    return stats
            except Exception:
                pass
            stats["error"] = "HTTP 401 (Authentication Required)"
            return stats
        elif r_ds.status_code == 403:
            try:
                r_ver = smart_request(
                    "get",
                    f"{base_url}/api/info/version",
                    headers=headers,
                    timeout=timeout,
                    **extra_kwargs,
                )
                if r_ver.status_code == 200 and r_ver.json().get("status") == "OK":
                    stats["is_dataverse"] = True
                    stats["requires_token"] = True
                    ver = r_ver.json().get("data", {}).get("version", "")
                    stats["version"] = ver
                    stats["error"] = "Requires Token (pass -k/--api-token)"
                    return stats
            except Exception:
                pass
            if "just a moment" in r_ds.text.lower() or "cloudflare" in r_ds.text.lower():
                stats["error"] = "Cloudflare WAF / Bot Protection"
            else:
                stats["error"] = "HTTP 403 (Access Denied / WAF)"
            return stats
        elif r_ds.status_code == 202:
            stats["error"] = "AWS ELB / WAF (HTTP 202)"
            return stats
        elif r_ds.status_code in (404, 502, 503):
            stats["error"] = f"HTTP {r_ds.status_code} (Inactive / Not Found)"
            return stats
        else:
            stats["error"] = f"HTTP {r_ds.status_code}"
            return stats
    except requests.exceptions.SSLError as e:
        stats["is_ssl_error"] = True
        stats["raw_ssl_error"] = str(e)
        err_str = str(e).lower()
        if (
            "unable to get local issuer certificate" in err_str
            or "unable to verify the first certificate" in err_str
            or "missing intermediate" in err_str
            or "incomplete chain" in err_str
        ):
            stats["error"] = "SSL: Missing Intermediate CA / Incomplete Chain"
        elif "expired" in err_str:
            stats["error"] = "SSL: Certificate Expired"
        elif "hostname" in err_str and ("mismatch" in err_str or "doesn't match" in err_str):
            stats["error"] = "SSL: Hostname Mismatch"
        elif "self-signed" in err_str or "self signed" in err_str:
            stats["error"] = "SSL: Self-Signed Certificate"
        else:
            stats["error"] = "SSL / TLS Certificate Error"
        return stats
    except requests.exceptions.ConnectionError:
        stats["error"] = "Unreachable (DNS / Connection Failure)"
        return stats
    except requests.exceptions.Timeout:
        stats["error"] = f"Timeout ({timeout}s)"
        return stats
    except Exception as e:
        stats["error"] = str(e)
        return stats

    return stats


def fetch_server_stats(
    host: str,
    query: str | None = None,
    api_token: str | None = None,
    timeout: int = 10,
    repo_root: Path | None = None,
    refresh_cache: bool = False,
    cache_ttl_hours: float = 24.0,
) -> dict[str, int | bool | str | float | None]:
    """Retrieve counts of datasets, total files, and tabular data files from a Dataverse server."""
    clean_host = host.replace("https://", "").replace("http://", "").strip("/")
    if "/" in clean_host:
        clean_host = clean_host.split("/", 1)[0]

    is_explicit_http = host.startswith("http://")
    primary_scheme = "http" if is_explicit_http else "https"
    base_url = f"http://{clean_host}" if is_explicit_http else f"https://{clean_host}"

    solr_query = query if query else "*"
    encoded_query = urllib.parse.quote(solr_query)
    headers = get_request_headers(host=clean_host, api_token=api_token, repo_root=repo_root)

    target_repo = repo_root
    if not target_repo:
        env_repo = get_repository_root_from_env()
        if env_repo:
            target_repo = env_repo
        else:
            target_repo = Path.cwd() / ".cache"

    cache_file = (target_repo / clean_host / ".stats_cache.json") if target_repo else None

    # Check 24h local cache
    if cache_file and cache_file.exists() and not refresh_cache:
        try:
            with open(cache_file, encoding="utf-8") as f:
                cdata = json.load(f)
                cached_at_str = cdata.get("cached_at")
                if cached_at_str and cdata.get("query") == solr_query:
                    dt = datetime.fromisoformat(cached_at_str)
                    age_hours = (datetime.now(UTC) - dt).total_seconds() / 3600.0
                    if age_hours < cache_ttl_hours:
                        cdata["cached"] = True
                        cdata["availability"] = classify_server_availability(
                            status="cached" if cdata.get("is_dataverse") else "offline",
                            is_dataverse=bool(cdata.get("is_dataverse")),
                            error=cdata.get("error"),
                            requires_token=bool(cdata.get("requires_token")),
                        )
                        return cdata
        except Exception:
            pass

    t0 = time.time()

    def _save_and_return(result_stats: dict[str, Any]) -> dict[str, Any]:
        result_stats["latency_seconds"] = round(time.time() - t0, 2)
        result_stats["availability"] = classify_server_availability(
            status=result_stats.get("status") or ("online" if result_stats.get("is_dataverse") else "offline"),
            is_dataverse=bool(result_stats.get("is_dataverse")),
            error=result_stats.get("error"),
            requires_token=bool(result_stats.get("requires_token")),
        )
        if cache_file:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                save_payload = dict(result_stats)
                save_payload["server"] = clean_host
                save_payload["query"] = solr_query
                save_payload["cached_at"] = datetime.now(UTC).isoformat()
                with open(cache_file, "w", encoding="utf-8") as f:
                    json.dump(save_payload, f, indent=2)
            except Exception:
                pass
        return result_stats

    cached_bundle = get_ca_bundle_for_host(clean_host) if primary_scheme == "https" else None
    stats = _probe_dataverse_url(base_url, clean_host, headers, timeout, encoded_query, verify=cached_bundle)

    if cached_bundle and stats.get("is_dataverse"):
        stats["aia_repaired"] = True
        stats["ca_bundle"] = cached_bundle

    # If primary was HTTPS and SSL failed, attempt AIA intermediate CA chasing
    if primary_scheme == "https" and stats.get("is_ssl_error"):
        err_str = str(stats.get("raw_ssl_error") or stats.get("error") or "").lower()
        if (
            "unable to get local issuer certificate" in err_str
            or "incomplete chain" in err_str
            or "missing intermediate" in err_str
        ):
            try:
                aia_bundle = resolve_aia_intermediate_ca(clean_host, port=443, timeout=min(5, timeout))
                if aia_bundle:
                    aia_stats = _probe_dataverse_url(
                        base_url,
                        clean_host,
                        headers,
                        timeout=timeout,
                        encoded_query=encoded_query,
                        verify=str(aia_bundle),
                    )
                    if aia_stats.get("is_dataverse"):
                        stats = aia_stats
                        stats["aia_repaired"] = True
                        stats["ca_bundle"] = str(aia_bundle)
                        stats["is_ssl_error"] = False
                        stats["raw_ssl_error"] = None
                        stats["error"] = None
            except Exception:
                pass

    # If primary was HTTPS and still failed with SSL error (and not repaired by AIA), check HTTP fallback
    if primary_scheme == "https" and not stats.get("is_dataverse") and stats.get("is_ssl_error"):
        try:
            http_url = f"http://{clean_host}"
            http_stats = _probe_dataverse_url(
                http_url, clean_host, headers, timeout=timeout, encoded_query=encoded_query
            )
            if http_stats.get("is_dataverse"):
                stats = http_stats
                stats["http_fallback"] = True
                stats["is_ssl_error"] = False
                stats["raw_ssl_error"] = None
                stats["error"] = None
                base_url = http_url
        except Exception:
            pass

    if not stats.get("is_dataverse"):
        return _save_and_return(stats)

    active_verify = stats.get("ca_bundle") or cached_bundle
    file_kwargs: dict[str, Any] = {"verify": active_verify} if active_verify is not None else {}

    def _fetch_file_count(url: str) -> int:
        try:
            r = smart_request("get", url, headers=headers, timeout=timeout, **file_kwargs)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict) and "data" in data:
                    return int(data["data"].get("total_count", 0))
        except Exception:
            pass
        return 0

    url_files = f"{base_url}/api/search?q={encoded_query}&type=file&per_page=1"
    url_tab = f"{base_url}/api/search?q={encoded_query}&type=file&fq=fileTypeGroupFacet:%22Tabular%20Data%22&per_page=1"

    with ThreadPoolExecutor(max_workers=2) as sub_executor:
        f_files = sub_executor.submit(_fetch_file_count, url_files)
        f_tab = sub_executor.submit(_fetch_file_count, url_tab)
        stats["files"] = f_files.result()
        stats["tabular_files"] = f_tab.result()

    return _save_and_return(stats)


def fetch_active_datasets(
    host: str,
    query: str | None = None,
    since_date: str | None = None,
    limit: int | None = None,
    target_doi: str | None = None,
    server_dir: Path | None = None,
    refresh_catalog: bool = False,
    cache_ttl_hours: float = 24.0,
    per_page: int = 100,
    verbose: bool = False,
    tabular_only: bool = True,
    api_token: str | None = None,
    catalog_progress_callback: Any | None = None,
) -> dict[str, dict]:
    """Search for active datasets using Search API or DOI target with local 24h catalog caching."""
    effective_limit = None if limit == 0 else limit
    base_url = f"https://{host}" if not host.startswith("http") else host
    headers = get_request_headers(host=host, api_token=api_token, repo_root=server_dir.parent if server_dir else None)

    # Check local catalog cache if server_dir is provided and refresh_catalog is False
    if server_dir and not refresh_catalog:
        cache_file = server_dir / ".catalog_cache.json"
        if cache_file.exists():
            try:
                with open(cache_file, encoding="utf-8") as f:
                    cache_data = json.load(f)

                cached_at_iso = cache_data.get("cached_at")
                cached_query = cache_data.get("query")
                cached_since = cache_data.get("since_date")
                cached_doi = cache_data.get("target_doi")
                cached_limit = cache_data.get("limit")
                cached_tabular = cache_data.get("tabular_only", False)
                cached_datasets = cache_data.get("datasets", {})

                if cached_at_iso:
                    cached_dt = datetime.fromisoformat(cached_at_iso)
                    now_dt = datetime.now(UTC)
                    age_hours = (now_dt - cached_dt).total_seconds() / 3600.0

                    criteria_matches = (
                        cached_query == query
                        and cached_since == since_date
                        and cached_doi == target_doi
                        and cached_tabular == tabular_only
                    )
                    limit_valid = (limit is not None and cached_limit is not None and cached_limit >= limit) or (
                        cached_limit is None
                    )

                    if age_hours < cache_ttl_hours and criteria_matches and limit_valid and cached_datasets:
                        result_datasets = {}
                        for pid, d_info in cached_datasets.items():
                            result_datasets[pid] = d_info
                            if effective_limit and len(result_datasets) >= effective_limit:
                                break

                        msg = (
                            f"[CACHE] Using cached catalog from {cache_file.name} ("
                            f"{len(result_datasets)} records, cached {age_hours:.1f}h ago, TTL {cache_ttl_hours}h)"
                        )
                        if verbose:
                            console.print(f"[bold cyan]  {msg}[/bold cyan]")
                        file_logger.log(msg, level="CACHE")
                        return result_datasets
            except Exception as e:
                file_logger.log(f"[CACHE] Could not read cache file {cache_file}: {e}", level="WARNING")

    active_datasets = {}

    if target_doi:
        clean_doi = normalize_doi(target_doi)
        solr_query = f'dsPersistentId:"{clean_doi}" OR "{clean_doi}" OR "{target_doi.strip()}"'
    else:
        solr_query = query if query else "*"

    if since_date and not target_doi:
        solr_date = parse_date_to_iso(since_date)
        solr_query += f" AND publicationDate:[{solr_date}T00:00:00Z TO NOW]"

    search_type = "file" if tabular_only else "dataset"
    fq_param = '&fq=fileTypeGroupFacet:"Tabular%20Data"' if tabular_only else ""

    start = 0
    while True:
        encoded_query = urllib.parse.quote(solr_query)
        url = f"{base_url}/api/search?q={encoded_query}&type={search_type}{fq_param}&per_page={per_page}&start={start}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        file_logger.log(f"[API] GET {url}")

        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code != 200:
                msg = f"[API] Search API error HTTP {r.status_code}"
                if verbose:
                    console.print(f"[bold red]  {msg}[/bold red]")
                file_logger.log(msg, level="ERROR")
                break
            res = r.json().get("data", {})
            items = res.get("items", [])
            total_count = res.get("total_count", 0)

            if start == 0:
                target_type_str = "tabular files" if tabular_only else "datasets"
                match_info = f"Found {total_count:,} total matching {target_type_str} on {host}"
                if effective_limit:
                    match_info += f" (harvesting up to limit of {effective_limit:,} datasets)"
                console.print(f"  [dim cyan]• {match_info}[/dim cyan]")
                file_logger.log(f"[API] {match_info}")

            if not items:
                break

            for item in items:
                if tabular_only:
                    global_id = item.get("dataset_persistent_id")
                    item_name = item.get("dataset_name") or item.get("name")
                    updated_at = item.get("published_at") or item.get("updated_at")
                else:
                    global_id = item.get("global_id")
                    item_name = item.get("name")
                    updated_at = item.get("updated_at")

                if global_id:
                    if global_id not in active_datasets:
                        active_datasets[global_id] = {
                            "global_id": global_id,
                            "name": item_name,
                            "updated_at": updated_at,
                            "published_at": item.get("published_at"),
                        }
                    else:
                        # For multi-file datasets, track the latest/maximum timestamp deterministically
                        cur_ts = active_datasets[global_id].get("updated_at")
                        if updated_at and (not cur_ts or updated_at > cur_ts):
                            active_datasets[global_id]["updated_at"] = updated_at
                        if item.get("published_at") and not active_datasets[global_id].get("published_at"):
                            active_datasets[global_id]["published_at"] = item.get("published_at")

                    if effective_limit and len(active_datasets) >= effective_limit:
                        msg = f"[API] Reached record limit ({effective_limit})"
                        if verbose:
                            console.print(f"[dim]  {msg}[/dim]")
                        file_logger.log(msg)
                        break

            target_total = min(total_count, effective_limit) if effective_limit else total_count
            if catalog_progress_callback:
                catalog_progress_callback(
                    retrieved_count=len(active_datasets),
                    total_count=target_total,
                    server_total=total_count,
                    start=start + len(items),
                )

            if effective_limit and len(active_datasets) >= effective_limit:
                break

            start += per_page
            if start >= total_count:
                break
        except Exception as e:
            msg = f"[API] Exception querying Search API: {e}"
            if verbose:
                console.print(f"[bold red]  {msg}[/bold red]")
            file_logger.log(msg, level="ERROR")
            break

    # Direct fallback if Search API didn't return items for an explicit DOI query
    if target_doi and not active_datasets:
        clean_doi = normalize_doi(target_doi)
        active_datasets[clean_doi] = {
            "global_id": clean_doi,
            "name": clean_doi,
            "updated_at": None,
            "published_at": None,
        }

    msg = f"[API] Active datasets retrieved: {len(active_datasets)}"
    if verbose:
        console.print(f"[dim]  {msg}[/dim]")
    file_logger.log(msg)

    # Save to server root catalog cache
    if server_dir and active_datasets:
        cache_file = server_dir / ".catalog_cache.json"
        try:
            server_dir.mkdir(parents=True, exist_ok=True)
            cache_content = {
                "cached_at": datetime.now(UTC).isoformat(),
                "server": host,
                "query": query,
                "since_date": since_date,
                "target_doi": target_doi,
                "limit": effective_limit,
                "tabular_only": tabular_only,
                "count": len(active_datasets),
                "datasets": active_datasets,
            }
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(cache_content, f, indent=2)
            msg = f"[CACHE] Saved server dataset catalog cache to {cache_file.name} ({len(active_datasets)} records)"
            if verbose:
                console.print(f"[dim]  {msg}[/dim]")
            file_logger.log(msg, level="CACHE")
        except Exception as e:
            file_logger.log(f"[CACHE] Failed writing catalog cache to {cache_file}: {e}", level="WARNING")

    return active_datasets


ALL_SUPPORTED_FORMATS = [
    "croissant",
    "croissant_slim",
    "native",
    "ddi",
    "oai_ddi",
    "schema.org",
    "datacite",
    "oai_ore",
    "dcterms",
]


def normalize_formats(formats_input: str | list[str] | None) -> list[str]:
    """Parse comma-separated or list of metadata formats into a clean list."""
    if not formats_input:
        return []
    if isinstance(formats_input, str):
        raw_list = [formats_input]
    else:
        raw_list = list(formats_input)

    parsed = []
    for entry in raw_list:
        for fmt in entry.split(","):
            fmt_clean = fmt.strip().lower()
            if not fmt_clean:
                continue
            if fmt_clean == "all":
                return list(ALL_SUPPORTED_FORMATS)
            if fmt_clean in ("croissant-slim", "croissantslim"):
                fmt_clean = "croissant_slim"
            elif fmt_clean == "schemaorg":
                fmt_clean = "schema.org"
            elif fmt_clean in ("oai-ddi", "oaiddi"):
                fmt_clean = "oai_ddi"
            elif fmt_clean in ("oai-ore", "ore", "oaiore"):
                fmt_clean = "oai_ore"
            elif fmt_clean in ("dc", "dublin_core", "dublincore", "oai_dc", "oai-dc"):
                fmt_clean = "dcterms"
            if fmt_clean in ALL_SUPPORTED_FORMATS and fmt_clean not in parsed:
                parsed.append(fmt_clean)
    return parsed


def fetch_metadata_record(
    host: str,
    pid: str,
    metadata_format: str = "croissant",
    verbose: bool = False,
    api_token: str | None = None,
) -> tuple[bytes | None, str, str | None]:
    """
    Fetch dataset metadata in the specified format.
    Returns (content_bytes, file_extension, error_reason).
    """
    base_host = f"https://{host}" if not host.startswith("http") else host
    fmt = metadata_format.strip().lower()
    headers = get_request_headers(host=host, api_token=api_token)

    if fmt == "croissant":
        if verbose:
            console.print(f"[dim]  [API] Fetching Croissant ML record for PID: {pid}[/dim]")
        url = f"{base_host}/api/datasets/export?exporter=croissant&persistentId={urllib.parse.quote(pid)}"
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".croissant.json", None
                return None, ".croissant.json", "Empty metadata response from server (0 bytes)"
            elif r.status_code in (400, 404, 501) and Croissant is not None:
                try:
                    croissant = Croissant(doi=pid, host=base_host)
                    rec = croissant.get_record()
                    if rec and "error" not in rec:
                        return json.dumps(rec, indent=2, ensure_ascii=False).encode("utf-8"), ".croissant.json", None
                    elif rec and "error" in rec:
                        return None, ".croissant.json", f"Croissant exception: {rec['error']}"
                except Exception as py_err:
                    return None, ".croissant.json", f"Croissant exception: {py_err}"

            err_reason = _extract_http_error_reason(r)
            if r.status_code in (404, 501):
                return None, ".croissant.json", f"Format 'croissant' not supported on server (HTTP {r.status_code})"
            return None, ".croissant.json", err_reason
        except Exception as e:
            if Croissant is not None:
                try:
                    croissant = Croissant(doi=pid, host=base_host)
                    rec = croissant.get_record()
                    if rec and "error" not in rec:
                        return json.dumps(rec, indent=2, ensure_ascii=False).encode("utf-8"), ".croissant.json", None
                    elif rec and "error" in rec:
                        return None, ".croissant.json", f"Croissant exception: {rec['error']}"
                except Exception as py_err:
                    return None, ".croissant.json", f"Croissant exception: {py_err}"
            return None, ".croissant.json", f"Croissant export error: {e}"

    elif fmt in ("croissant_slim", "croissant-slim", "croissantslim"):
        url = f"{base_host}/api/datasets/export?exporter=croissantSlim&persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".croissant-slim.json", None
                return None, ".croissant-slim.json", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".croissant-slim.json", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".croissant-slim.json", err_msg

    elif fmt == "native":
        url = f"{base_host}/api/datasets/:persistentId/?persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".dataverse.json", None
                return None, ".dataverse.json", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".dataverse.json", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".dataverse.json", err_msg

    elif fmt == "ddi":
        url = f"{base_host}/api/datasets/export?exporter=ddi&persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".ddi-c.xml", None
                return None, ".ddi-c.xml", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".ddi-c.xml", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".ddi-c.xml", err_msg

    elif fmt in ("oai_ddi", "oai-ddi"):
        url = f"{base_host}/api/datasets/export?exporter=oai_ddi&persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".oai-ddi.xml", None
                return None, ".oai-ddi.xml", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".oai-ddi.xml", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".oai-ddi.xml", err_msg

    elif fmt in ("schema.org", "schemaorg"):
        url = f"{base_host}/api/datasets/export?exporter=schema.org&persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".schema.json", None
                return None, ".schema.json", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".schema.json", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".schema.json", err_msg

    elif fmt == "datacite":
        url = f"{base_host}/api/datasets/export?exporter=oai_datacite&persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".datacite.xml", None
                return None, ".datacite.xml", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".datacite.xml", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".datacite.xml", err_msg

    elif fmt in ("oai_ore", "oai-ore", "ore", "oaiore"):
        url = f"{base_host}/api/datasets/export?exporter=OAI_ORE&persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".ore.json", None
                return None, ".ore.json", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".ore.json", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".ore.json", err_msg

    elif fmt in ("dcterms", "dc", "dublin_core", "dublincore", "oai_dc", "oai-dc"):
        url = f"{base_host}/api/datasets/export?exporter=dcterms&persistentId={urllib.parse.quote(pid)}"
        if verbose:
            console.print(f"[dim]  [API] GET {url}[/dim]")
        try:
            r = smart_request("get", url, headers=headers, timeout=20)
            if r.status_code == 200:
                if r.content and len(r.content.strip()) > 0:
                    return r.content, ".dcterms.xml", None
                return None, ".dcterms.xml", "Empty metadata response from server (0 bytes)"
            else:
                err_msg = _extract_http_error_reason(r)
                if verbose:
                    console.print(f"[bold red]  [API] {err_msg} for {url}[/bold red]")
                return None, ".dcterms.xml", err_msg
        except Exception as e:
            err_msg = str(e)
            if verbose:
                console.print(f"[bold red]  [API] Exception for {url}: {e}[/bold red]")
            return None, ".dcterms.xml", err_msg

    return None, ".croissant.json", "Unsupported format"


def fetch_oai_deletions(
    host: str,
    since_date: str | None = None,
    verbose: bool = False,
    api_token: str | None = None,
) -> set[str]:
    """Query Dataverse OAI-PMH endpoint to find deleted dataset PIDs."""
    deleted_pids = set()
    base_url = f"https://{host}" if not host.startswith("http") else host
    oai_url = f"{base_url}/oai?verb=ListRecords&metadataPrefix=oai_dc"
    headers = get_request_headers(api_token)

    if since_date:
        oai_url += f"&from={parse_date_to_iso(since_date)}"

    if verbose:
        console.print(f"[dim]  [OAI] GET {oai_url}[/dim]")

    try:
        r = smart_request("get", oai_url, headers=headers, timeout=20)
        if r.status_code == 200:
            root = ET.fromstring(r.content)
            # Namespace map for OAI-PMH
            ns = {"oai": "http://www.openarchives.org/OAI/2.0/"}
            for header in root.findall(".//oai:header", ns):
                status = header.attrib.get("status")
                if status == "deleted":
                    identifier = header.findtext("oai:identifier", namespaces=ns)
                    if identifier:
                        deleted_pids.add(identifier)
    except Exception as e:
        if verbose:
            console.print(f"[dim]  [OAI] OAI-PMH check skipped/failed: {e}[/dim]")

    if verbose and deleted_pids:
        console.print(f"[dim]  [OAI] Found {len(deleted_pids)} deletion tombstone(s)[/dim]")
    return deleted_pids


class ServerHarvester:
    """Manages harvesting, diff detection, and file persistence for a single Dataverse server."""

    def __init__(self, host: str, repo_root: Path):
        self.host = host.replace("https://", "").replace("http://", "").strip("/")
        self.server_dir = repo_root / self.host
        self.manifest_file = self.server_dir / ".manifest.json"
        self.manifest = self._load_manifest()

    def _load_manifest(self) -> dict:
        if self.manifest_file.exists():
            try:
                with open(self.manifest_file, encoding="utf-8") as f:
                    data = json.load(f)
                    if "errors" not in data:
                        data["errors"] = {}
                    return data
            except Exception:
                pass
        return {
            "server": self.host,
            "last_synced_at": None,
            "records": {},
            "errors": {},
        }

    def _save_manifest(self):
        self.server_dir.mkdir(parents=True, exist_ok=True)
        self.manifest["last_synced_at"] = datetime.now(UTC).isoformat()
        with open(self.manifest_file, "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, indent=2)

    def sync(
        self,
        query: str | None = None,
        since_date: str | None = None,
        dry_run: bool = False,
        limit: int | None = None,
        metadata_formats: str | list[str] = "croissant",
        verbose: bool = False,
        target_doi: str | None = None,
        refresh_catalog: bool = False,
        cache_ttl_hours: float = 24.0,
        retry_errors: bool = False,
        force_verify: bool = False,
        tabular_only: bool = True,
        api_token: str | None = None,
        progress_callback=None,
        catalog_progress_callback=None,
    ) -> dict[str, list[Any]]:
        """Perform intelligent incremental sync (Additions, Updates, Deletions)."""
        effective_limit = None if limit == 0 else limit
        stats: dict[str, list[Any]] = {
            "datasets": [],
            "added": [],
            "updated": [],
            "deleted": [],
            "unchanged": [],
            "errors": [],
        }
        target_formats = normalize_formats(metadata_formats)

        if verbose:
            console.print(f"[bold cyan]── Syncing Server: {self.host} ──[/bold cyan]")

        active_datasets = fetch_active_datasets(
            self.host,
            query=query,
            since_date=since_date,
            limit=effective_limit,
            target_doi=target_doi,
            server_dir=self.server_dir,
            refresh_catalog=refresh_catalog,
            cache_ttl_hours=cache_ttl_hours,
            verbose=verbose,
            tabular_only=tabular_only,
            api_token=api_token,
            catalog_progress_callback=catalog_progress_callback,
        )
        stats["datasets"] = list(active_datasets.keys())
        if not active_datasets and not target_doi:
            server_check = fetch_server_stats(self.host, api_token=api_token)
            if not server_check.get("is_dataverse"):
                err_msg = str(server_check.get("error") or "Unreachable or not a valid Dataverse server")
                stats["errors"].append(
                    {
                        "key": self.host,
                        "pid": self.host,
                        "format": "-",
                        "reason": err_msg,
                    }
                )
                msg = f"Host '{self.host}' is unreachable or not a valid Dataverse server: {err_msg}"
                console.print(f"  [bold red][!] {msg}[/bold red]")
                file_logger.log(msg, level="ERROR")
                if self.server_dir.exists() and not any(self.server_dir.iterdir()):
                    try:
                        self.server_dir.rmdir()
                    except Exception:
                        pass
                return stats

        manifest_records = self.manifest.get("records", {})
        existing_keys = set(manifest_records.keys())
        current_active_pids = set(active_datasets.keys())

        # Determine Deletions:
        # Only detect and prune deleted datasets when performing a complete, unconstrained sync of the server
        # (i.e. no target DOI, no limit / unlimited, no search query filter, and no since_date filter).
        # When a limit or filter is active, omitted datasets are simply outside the harvest window and
        # MUST NOT be deleted.
        can_prune_deletions = (
            not target_doi and effective_limit is None and not query and not since_date and bool(active_datasets)
        )
        if can_prune_deletions:
            for key in list(existing_keys):
                rec_info = manifest_records.get(key, {})
                pid = rec_info.get("global_id") or key.split("::")[0]
                if pid not in current_active_pids:
                    rel_path = rec_info.get("path") or rec_info.get("filename")
                    file_path = self.server_dir / rel_path if rel_path else None

                    stats["deleted"].append(key)
                    msg = f"DELETED: {key} -> removing {rel_path}"
                    if verbose:
                        console.print(f"  [bold red][-] {msg}[/bold red]")
                    file_logger.log(msg, level="DELETE")

                    if not dry_run:
                        if file_path and file_path.exists():
                            file_path.unlink()
                            # Clean up metadata directory if empty
                            metadata_dir = file_path.parent
                            if metadata_dir.exists() and not any(metadata_dir.iterdir()):
                                metadata_dir.rmdir()
                            # Clean up parent dataset directory if empty
                            dataset_dir = metadata_dir.parent
                            if (
                                dataset_dir.exists()
                                and dataset_dir != self.server_dir
                                and not any(dataset_dir.iterdir())
                            ):
                                dataset_dir.rmdir()

                        if key in self.manifest["records"]:
                            del self.manifest["records"][key]

        # Determine Additions and Updates across all requested formats:
        server_exporters = fetch_server_export_formats(
            self.host,
            verbose=verbose,
            repo_root=self.server_dir.parent,
        )
        unsupported_formats: set[str] = set()

        for fmt in target_formats:
            if not is_format_supported_on_server(fmt, server_exporters):
                unsupported_formats.add(fmt)
                available_str = f" (available: {', '.join(sorted(server_exporters))})" if server_exporters else ""
                msg = f"Exporter format '{fmt}' is not installed on {self.host}{available_str} - skipping."
                console.print(f"  [bold yellow][!] {msg}[/bold yellow]")
                file_logger.log(msg, level="WARNING")

        active_target_formats = [f for f in target_formats if f not in unsupported_formats]
        total_items = len(active_datasets) * len(active_target_formats)
        current_item = 0

        for pid, meta in active_datasets.items():
            for fmt in target_formats:
                if fmt in unsupported_formats:
                    continue
                current_item += 1
                if progress_callback:
                    progress_callback(current_item, total_items, pid, fmt, meta)

                rec_key = f"{pid}::{fmt}"

                # Check if this record is already flagged with a non-recoverable error in manifest
                manifest_errors = self.manifest.get("errors", {})
                if rec_key in manifest_errors and not retry_errors:
                    cached_err_reason = manifest_errors[rec_key].get("reason", "Non-recoverable error")
                    error_item = {
                        "key": rec_key,
                        "pid": pid,
                        "name": meta.get("name"),
                        "format": fmt,
                        "reason": f"[Manifest Cached Error] {cached_err_reason}",
                    }
                    stats["errors"].append(error_item)
                    msg = f"SKIPPED (flagged non-recoverable error in manifest): {rec_key}"
                    if verbose:
                        console.print(f"  [dim yellow][!] {msg}[/dim yellow]")
                    file_logger.log(msg, level="SKIP_ERR")
                    continue

                ext = get_format_extension(fmt)
                file_path, rel_path = get_dataset_metadata_path(self.server_dir, pid, ext=ext)
                is_new = rec_key not in existing_keys or not file_path.exists()

                # Fast Timestamp Check: If dataset file exists and Search API timestamp matches manifest,
                # skip HTTP download entirely!
                meta_updated_at = meta.get("updated_at") or meta.get("published_at")
                prev_record = manifest_records.get(rec_key, {})
                prev_updated_at = prev_record.get("updated_at")

                if (
                    not is_new
                    and meta_updated_at
                    and prev_updated_at
                    and meta_updated_at == prev_updated_at
                    and not force_verify
                ):
                    stats["unchanged"].append(rec_key)
                    msg = f"UNCHANGED: {rec_key} (timestamp match: {meta_updated_at})"
                    if verbose:
                        console.print(f"  [dim][=] UNCHANGED: {rec_key} (timestamp match)[/dim]")
                    file_logger.log(msg, level="SKIP")
                    continue

                if is_new:
                    action = "added"
                else:
                    action = "updated"

                if dry_run:
                    stats[action].append(rec_key)
                    msg = f"{action.upper()} (dry-run): {rec_key} -> {rel_path}"
                    if verbose:
                        symbol = (
                            "[bold green][+] ADDED (dry-run):[/bold green]"
                            if is_new
                            else "[bold yellow][Δ] UPDATED (dry-run):[/bold yellow]"
                        )
                        console.print(f"  {symbol} {rec_key} -> {rel_path}")
                    file_logger.log(msg, level="DRYRUN")
                    continue

                # Fetch Metadata Record with retry for rate limits (HTTP 429 / 503)
                max_retries = 2
                content_bytes = None
                last_err_msg = None

                for attempt in range(max_retries):
                    content_bytes, _, last_err_msg = fetch_metadata_record(
                        self.host, pid, metadata_format=fmt, verbose=verbose
                    )
                    if content_bytes:
                        break
                    # If error is non-recoverable (Croissant validation, 404, 400, 403, empty response),
                    # abort retries immediately
                    if is_non_recoverable_error(last_err_msg):
                        if verbose:
                            console.print(
                                f"  [dim red]  [API] Non-recoverable error for {rec_key}; skipping retries.[/dim red]"
                            )
                        break
                    if attempt < max_retries - 1:
                        time.sleep(1 * (attempt + 1))

                try:
                    if content_bytes:
                        content_hash = hashlib.sha256(content_bytes).hexdigest()

                        # Check if updated content actually changed
                        previous_hash = manifest_records.get(rec_key, {}).get("sha256")
                        if not is_new and previous_hash == content_hash:
                            stats["unchanged"].append(rec_key)
                            # Store updated_at for future fast timestamp checks
                            self.manifest["records"][rec_key]["updated_at"] = meta_updated_at
                            msg = f"UNCHANGED: {rec_key} (SHA-256 match)"
                            if verbose:
                                console.print(f"  [dim][=] UNCHANGED: {rec_key} (SHA-256 match)[/dim]")
                            file_logger.log(msg, level="SKIP")
                            continue  # Content unchanged, skip re-write

                        file_path.parent.mkdir(parents=True, exist_ok=True)
                        with open(file_path, "wb") as f:
                            f.write(content_bytes)

                        self.manifest["records"][rec_key] = {
                            "global_id": pid,
                            "path": rel_path,
                            "dataset_dir": file_path.parent.name,
                            "filename": file_path.name,
                            "format": fmt,
                            "harvested_at": datetime.now(UTC).isoformat(),
                            "updated_at": meta_updated_at,
                            "sha256": content_hash,
                            "name": meta.get("name"),
                        }
                        if "errors" in self.manifest and rec_key in self.manifest["errors"]:
                            del self.manifest["errors"][rec_key]

                        stats[action].append(rec_key)
                        action_label = "ADDED" if is_new else "UPDATED"
                        msg = f"{action_label}: {rec_key} -> {rel_path}"
                        if verbose:
                            symbol = (
                                "[bold green][+] ADDED:[/bold green]"
                                if is_new
                                else "[bold yellow][Δ] UPDATED:[/bold yellow]"
                            )
                            console.print(f"  {symbol} {rec_key} -> {rel_path}")
                        file_logger.log(msg, level=action_label)
                    else:
                        if is_format_unsupported_error(last_err_msg) and fmt not in unsupported_formats:
                            unsupported_formats.add(fmt)
                            error_item = {
                                "key": f"{self.host}::{fmt}",
                                "pid": f"{self.host} (all datasets)",
                                "name": "-",
                                "format": fmt,
                                "reason": (
                                    f"Format '{fmt}' not supported on server ({last_err_msg}) "
                                    "- skipped remaining datasets."
                                ),
                            }
                            stats["errors"].append(error_item)
                            msg = (
                                f"Format '{fmt}' is not supported on {self.host} ({last_err_msg}) "
                                "- skipping remaining records."
                            )
                            console.print(f"  [bold yellow][!] {msg}[/bold yellow]")
                            file_logger.log(msg, level="WARNING")
                        elif fmt not in unsupported_formats:
                            error_item = {
                                "key": rec_key,
                                "pid": pid,
                                "name": meta.get("name"),
                                "format": fmt,
                                "reason": last_err_msg or "Empty metadata response",
                            }
                            stats["errors"].append(error_item)
                            msg = f"ERROR: {rec_key} ({error_item['reason']})"
                            if verbose:
                                console.print(f"  [bold red][!] ERROR:[/bold red] {rec_key} ({error_item['reason']})")
                            file_logger.log(msg, level="ERROR")

                            if is_non_recoverable_error(last_err_msg) and not dry_run:
                                if "errors" not in self.manifest:
                                    self.manifest["errors"] = {}
                                self.manifest["errors"][rec_key] = {
                                    "global_id": pid,
                                    "format": fmt,
                                    "failed_at": datetime.now(UTC).isoformat(),
                                    "reason": last_err_msg,
                                    "non_recoverable": True,
                                }
                except Exception as e:
                    error_item = {
                        "key": rec_key,
                        "pid": pid,
                        "name": meta.get("name"),
                        "format": fmt,
                        "reason": str(e),
                    }
                    stats["errors"].append(error_item)
                    msg = f"ERROR: {rec_key} ({e})"
                    if verbose:
                        console.print(f"  [bold red][!] ERROR:[/bold red] {rec_key} ({e})")
                    file_logger.log(msg, level="ERROR")

                    if is_non_recoverable_error(str(e)) and not dry_run:
                        if "errors" not in self.manifest:
                            self.manifest["errors"] = {}
                        self.manifest["errors"][rec_key] = {
                            "global_id": pid,
                            "format": fmt,
                            "failed_at": datetime.now(UTC).isoformat(),
                            "reason": str(e),
                            "non_recoverable": True,
                        }

        if not dry_run:
            self._save_manifest()
            if verbose:
                console.print(f"[dim]  Saved manifest: {self.manifest_file}[/dim]")

        return stats


def display_server_stats(
    server: str = "ALL",
    country: str | None = None,
    query: str | None = None,
    api_token: str | None = None,
    refresh_cache: bool = False,
    cache_ttl_hours: float = 24.0,
    timeout: int = 10,
    repo_root: Path | None = None,
    workers: int = 8,
    installations: list[dict[str, str]] | None = None,
    console: Console | None = None,
    sort_by: str = "name",
    descending: bool | None = None,
    format: str = "table",
    output: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Display live dataset, total file, and tabular data file counts for Dataverse servers."""
    target_console = console or Console()
    clean_fmt = (format or "table").strip().lower()

    out_path: Path | None = None
    if output:
        out_str = str(output).strip()
        if out_str.lower() in ("auto", "__auto__", "-"):
            ext_map = {
                "json": "json",
                "markdown": "md",
                "md": "md",
                "csv": "csv",
                "table": "txt",
            }
            ext = ext_map.get(clean_fmt, "txt")
            out_path = Path(f"dartfx-dataverse.stats.{ext}")
        else:
            out_path = Path(out_str)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    if installations is None:
        fetch_target = None if server.upper() == "ALL" else server
        installations = get_global_installations(target_server=fetch_target, country_filter=country)

    if not installations:
        if out_path:
            if clean_fmt == "json":
                out_path.write_text("[]\n", encoding="utf-8")
            elif clean_fmt in ("markdown", "md"):
                out_path.write_text("No Dataverse servers found.\n", encoding="utf-8")
            elif clean_fmt == "csv":
                out_path.write_text("", encoding="utf-8")
            else:
                out_path.write_text(f"No Dataverse servers found matching filter '{server}'.\n", encoding="utf-8")
            target_console.print(f"[bold green]✓ Statistics saved to:[/] {out_path}")
        else:
            if clean_fmt == "json":
                target_console.print("[]")
            elif clean_fmt in ("markdown", "md"):
                target_console.print("No Dataverse servers found.")
            elif clean_fmt == "table":
                target_console.print(f"[bold red]No Dataverse servers found matching filter '{server}'.[/bold red]")
        return []

    suggestions_to_show = []
    raw_installations = fetch_raw_installations()
    fetch_target = None if server.upper() == "ALL" else server

    if api_token and fetch_target:
        for inst in installations:
            save_server_token(inst.get("hostname", ""), api_token, None)

    def _query_stat(inst_item: dict[str, str]) -> tuple[dict[str, str], dict[str, Any]]:
        h = inst_item.get("hostname", "")
        res = fetch_server_stats(
            h,
            query=query,
            api_token=api_token,
            timeout=timeout,
            repo_root=repo_root,
            refresh_cache=refresh_cache,
            cache_ttl_hours=float(cache_ttl_hours),
        )
        return inst_item, res

    stat_results: list[tuple[dict[str, str], dict[str, Any]]] = []

    stderr_console = Console(stderr=True)
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[bold green]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        MofNCompleteColumn(),
        TimeRemainingColumn(),
        TextColumn("[dim]{task.fields[server]}[/dim]"),
        console=stderr_console,
        transient=True,
    )

    max_workers = max(1, min(workers, len(installations)))
    executor = ThreadPoolExecutor(max_workers=max_workers)
    try:
        with progress:
            task_id = progress.add_task("Querying Dataverse servers...", total=len(installations), server="")
            futures = [executor.submit(_query_stat, inst) for inst in installations]
            for future in as_completed(futures):
                inst, stat = future.result()
                stat_results.append((inst, stat))
                progress.update(task_id, advance=1, server=inst.get("hostname", ""))
    except (KeyboardInterrupt, SystemExit):
        executor.shutdown(wait=False, cancel_futures=True)
        target_console.print("\n[yellow]Querying cancelled by user (Ctrl-C).[/yellow]")
        return []
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    clean_sort = (sort_by or "name").strip().lower()
    if descending is not None:
        reverse_sort = descending
    elif clean_sort in ("datasets", "dataset", "count", "files", "file", "tabular", "tabular_files"):
        reverse_sort = True
    else:
        reverse_sort = False

    def _sort_key(item: tuple[dict[str, str], dict[str, Any]]) -> Any:
        inst, stat = item
        if clean_sort in ("name", "server"):
            return (inst.get("name") or inst.get("hostname") or "").lower()
        elif clean_sort in ("country", "cc"):
            return (inst.get("country_code") or "ZZ").lower()
        elif clean_sort in ("datasets", "dataset", "count"):
            try:
                return int(stat.get("datasets") or 0)
            except (ValueError, TypeError):
                return 0
        elif clean_sort in ("files", "file"):
            try:
                return int(stat.get("files") or 0)
            except (ValueError, TypeError):
                return 0
        elif clean_sort in ("tabular", "tabular_files"):
            try:
                return int(stat.get("tabular_files") or 0)
            except (ValueError, TypeError):
                return 0
        elif clean_sort in ("latency", "lat", "time"):
            lat = stat.get("latency_seconds")
            return float(lat) if lat is not None else 9999.0
        elif clean_sort in ("status", "state"):
            return str(stat.get("error") or "online").lower()
        return (inst.get("name") or inst.get("hostname") or "").lower()

    stat_results.sort(key=_sort_key, reverse=reverse_sort)

    records: list[dict[str, Any]] = []
    for inst, stat in stat_results:
        host = inst.get("hostname", "")
        is_dv = bool(stat.get("is_dataverse"))
        err = stat.get("error")
        req_tok = bool(stat.get("requires_token"))
        url = f"https://{host}" if not host.startswith("http") else host

        if not is_dv:
            plain_status = str(err) if err else "Not a Dataverse server"
        elif stat.get("aia_repaired"):
            plain_status = "Online (AIA Fixed)"
        elif stat.get("http_fallback"):
            plain_status = "HTTP (SSL Failed)"
        elif req_tok:
            plain_status = "Auth Required"
        elif stat.get("cached"):
            plain_status = "Online (Cached)"
        else:
            plain_status = "Online"

        ver_val = format_version(stat.get("version")) if is_dv and stat.get("version") else "-"
        country_val = inst.get("country", "") or "Global"
        cc_val = inst.get("country_code", "-") or "-"

        ds_val = int(stat.get("datasets") or 0) if is_dv else None
        files_val = int(stat.get("files") or 0) if is_dv else None
        tab_val = int(stat.get("tabular_files") or 0) if is_dv else None
        pct_val = (
            f"{(tab_val / files_val * 100):.1f}%"
            if (files_val is not None and tab_val is not None and files_val > 0)
            else "0.0%"
        )

        availability = classify_server_availability(
            status=plain_status,
            is_dataverse=is_dv,
            error=err,
            requires_token=req_tok,
        )

        record: dict[str, Any] = {
            "platform": "dataverse",
            "name": inst.get("name") or host,
            "url": url,
            "hostname": host,
            "country": country_val,
            "country_code": cc_val,
            "version": ver_val if ver_val != "-" else None,
            "datasets": ds_val,
            "files": files_val,
            "tabular_files": tab_val,
            "tabular_percent": pct_val if is_dv else None,
            "latency_seconds": stat.get("latency_seconds"),
            "status": plain_status,
            "availability": availability,
            "is_dataverse": is_dv,
            "cached": bool(stat.get("cached")),
            "aia_repaired": bool(stat.get("aia_repaired")),
            "error": err,
        }
        records.append(record)

    if clean_fmt == "json":
        if out_path:
            out_path.write_text(json.dumps(records, indent=2, default=str) + "\n", encoding="utf-8")
            target_console.print(f"[bold green]✓ Statistics saved to:[/] {out_path}")
        else:
            target_console.print_json(json.dumps(records, default=str))
        return records

    if clean_fmt in ("markdown", "md"):
        md_lines: list[str] = [
            "| Hostname | Country | Version | Datasets | Files | Tabular | Tab % | Latency | Status |",
            "|:---|:---:|:---:|---:|---:|---:|---:|:---:|:---|",
        ]
        for r, (_inst, stat) in zip(records, stat_results, strict=False):
            host_disp = r["hostname"]
            link_url = r["url"]
            host_cell = f"[{host_disp}]({link_url})" if link_url else host_disp
            country_cell = r["country"] or "-"
            ver_cell = r["version"] or "-"
            ds_cell = f"{r['datasets']:,}" if r["datasets"] is not None else "-"
            files_cell = f"{r['files']:,}" if r["files"] is not None else "-"
            tab_cell = f"{r['tabular_files']:,}" if r["tabular_files"] is not None else "-"
            pct_cell = r["tabular_percent"] or "-"
            lat_badge = format_response_latency(
                r["latency_seconds"],
                is_online=r["is_dataverse"],
                requires_token=bool(stat.get("requires_token")),
                is_error=bool(stat.get("error")),
            )
            lat_cell = Text.from_markup(lat_badge).plain
            status_cell = r["status"]
            md_row = (
                f"| {host_cell} | {country_cell} | {ver_cell} | {ds_cell} | {files_cell} "
                f"| {tab_cell} | {pct_cell} | {lat_cell} | {status_cell} |"
            )
            md_lines.append(md_row)

        if len(records) > 1:
            accessible_count = sum(1 for r in records if r.get("availability") == "accessible")
            restricted_count = sum(1 for r in records if r.get("availability") == "restricted")
            offline_count = sum(1 for r in records if r.get("availability") == "offline")
            total_datasets = sum(
                int(r.get("datasets") or 0) for r in records if r.get("is_dataverse") and r.get("datasets")
            )
            md_lines.append("")
            md_lines.append(
                f"_Summary: {accessible_count} accessible • {restricted_count} restricted • "
                f"{offline_count} offline/inactive ({len(records)} servers) • "
                f"{total_datasets:,} total datasets indexed._"
            )

        if out_path:
            out_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
            target_console.print(f"[bold green]✓ Statistics saved to:[/] {out_path}")
        else:
            print("\n".join(md_lines))
        return records

    if clean_fmt == "csv":
        fieldnames = [
            "hostname",
            "name",
            "url",
            "country",
            "country_code",
            "version",
            "datasets",
            "files",
            "tabular_files",
            "tabular_percent",
            "latency_seconds",
            "status",
            "availability",
        ]
        if out_path:
            with open(out_path, "w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
                writer.writeheader()
                for r in records:
                    writer.writerow(r)
            target_console.print(f"[bold green]✓ Statistics saved to:[/] {out_path}")
        else:
            writer = csv.DictWriter(sys.stdout, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            for r in records:
                writer.writerow(r)
        return records

    # Default: Rich Table
    table = Table(
        title=f"Dataverse Server Statistics ({len(installations)} server(s))",
        header_style="bold magenta",
        expand=False,
    )
    table.add_column("Hostname", style="cyan", no_wrap=True)
    table.add_column("Country", style="green", no_wrap=True)
    table.add_column("Version", style="dim magenta", justify="center", no_wrap=True)
    table.add_column("Datasets", style="bold yellow", justify="right", no_wrap=True)
    table.add_column("Files", style="white", justify="right", no_wrap=True)
    table.add_column("Tabular", style="bold green", justify="right", no_wrap=True)
    table.add_column("Tab %", style="dim cyan", justify="right", no_wrap=True)
    table.add_column("Response", justify="left", no_wrap=True)
    table.add_column("Status / Note", style="italic")

    if len(records) > 1:
        accessible_count = sum(1 for r in records if r.get("availability") == "accessible")
        restricted_count = sum(1 for r in records if r.get("availability") == "restricted")
        offline_count = sum(1 for r in records if r.get("availability") == "offline")
        total_datasets = sum(
            int(r.get("datasets") or 0) for r in records if r.get("is_dataverse") and r.get("datasets")
        )
        table.caption = (
            f"[bold]Total:[/] [green]{accessible_count}[/green] accessible"
            f" • [yellow]{restricted_count}[/yellow] restricted"
            f" • [red]{offline_count}[/red] offline/inactive"
            f" ({len(records)} servers)"
            f" • [cyan]{total_datasets:,}[/cyan] datasets indexed"
        )

    for _r, (inst, counts) in zip(records, stat_results, strict=False):
        host = inst.get("hostname", "")
        is_dv = counts.get("is_dataverse", False)
        err = counts.get("error")

        url = f"https://{host}" if not host.startswith("http") else host
        clickable_host = f"[link={url}]{host}[/link]"

        ver_val = format_version(counts.get("version"))
        country_val = inst.get("country", "") or "Global"

        if counts.get("requires_token") and not counts.get("datasets"):
            resp_val = format_response_latency(counts.get("latency_seconds"), requires_token=True)
            table.add_row(
                clickable_host,
                country_val,
                ver_val,
                "-",
                "-",
                "-",
                "-",
                resp_val,
                "[bold yellow]Requires Token (-k)[/bold yellow]",
            )
        elif not is_dv:
            err_msg = str(err) if err else "Not a Dataverse server"
            resp_val = format_response_latency(counts.get("latency_seconds"), is_error=True)
            table.add_row(
                clickable_host,
                country_val,
                ver_val,
                "-",
                "-",
                "-",
                "-",
                resp_val,
                f"[bold red]{err_msg}[/bold red]",
            )
            if fetch_target:
                suggs = find_registry_suggestions(fetch_target, raw_installations)
                for s in suggs:
                    if s["hostname"].lower() != host.lower() and s not in suggestions_to_show:
                        suggestions_to_show.append(s)
        else:
            ds_count = int(counts["datasets"] or 0)
            files_count = int(counts["files"] or 0)
            tab_count = int(counts["tabular_files"] or 0)
            pct_str = f"{(tab_count / files_count * 100):.1f}%" if files_count > 0 else "0.0%"
            resp_val = format_response_latency(counts.get("latency_seconds"), is_online=True)

            status_text = "[bold green]Online[/bold green]"
            if counts.get("aia_repaired"):
                status_text = "[cyan]Online (AIA Fixed)[/cyan]"
            elif counts.get("http_fallback"):
                status_text = "[yellow]HTTP (SSL Failed)[/yellow]"
            elif counts.get("cached"):
                status_text += " [dim](cached)[/dim]"

            table.add_row(
                clickable_host,
                country_val,
                ver_val,
                f"{ds_count:,}",
                f"{files_count:,}",
                f"{tab_count:,}",
                pct_str,
                resp_val,
                status_text,
            )

    if out_path:
        buf = io.StringIO()
        file_console = Console(file=buf, color_system=None, width=120)
        file_console.print(table)
        plain_text = buf.getvalue()
        out_path.write_text(plain_text, encoding="utf-8")
        target_console.print(f"[bold green]✓ Statistics saved to:[/] {out_path}")
    else:
        target_console.print()
        target_console.print(table)

    if suggestions_to_show and not out_path:
        target_console.print()
        target_console.print(
            "[bold yellow]Did you mean one of these known Dataverse installations from the registry?[/bold yellow]"
        )
        for s in suggestions_to_show:
            target_console.print(f"  • [bold cyan]{s['hostname']}[/bold cyan] ({s['name']} - {s['country']})")
        target_console.print()

    return records


@app.command()
def harvest(
    output_dir: Annotated[
        Path | None,
        typer.Argument(
            help="Repository root directory on local disk where server subdirectories will be created.",
        ),
    ] = None,
    server: Annotated[
        str,
        typer.Option(
            "--server",
            "-s",
            envvar="DATAVERSE_SERVER",
            help="Target Dataverse server hostname (e.g. dataverse.nl, dataverse.harvard.edu) or ALL.",
        ),
    ] = "ALL",
    country: Annotated[
        str | None,
        typer.Option(
            "--country",
            "-c",
            help="Filter servers by 2-letter ISO code (e.g. NL, US, FR, DE, CA, GB) via ISO crosswalk.",
        ),
    ] = None,
    doi: Annotated[
        str | None,
        typer.Option(
            "--doi",
            "--pid",
            "-p",
            help="Target specific dataset DOI or Persistent ID (e.g. doi:10.34894/EOUMOE).",
        ),
    ] = None,
    since: Annotated[
        str | None,
        typer.Option(
            "--since",
            "--start-date",
            help="Harvest datasets added/updated since specified date (YYYY-MM-DD or 7d / 30d).",
        ),
    ] = None,
    query: Annotated[
        str | None,
        typer.Option(
            "--query",
            "-q",
            help="Filter datasets by keyword search query (e.g. climate, archaeology).",
        ),
    ] = None,
    metadata_format: Annotated[
        list[str] | None,
        typer.Option(
            "--format",
            "-f",
            help=(
                "[REQUIRED] Target metadata format(s): croissant, croissant_slim, native, ddi, oai_ddi, schema.org, "
                "datacite, oai_ore, dcterms, or 'all'."
            ),
        ),
    ] = None,
    limit: Annotated[
        int,
        typer.Option(
            "--limit",
            "-n",
            help="Maximum number of dataset records to harvest per server (default: 10, set to 0 for no limit).",
        ),
    ] = 10,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Preview additions, updates, and deletions without modifying local files.",
        ),
    ] = False,
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            "-v",
            help="Enable detailed activity logging (HTTP requests, file paths, diff actions).",
        ),
    ] = False,
    refresh_catalog: Annotated[
        bool,
        typer.Option(
            "--refresh-catalog",
            "--refresh",
            "-r",
            help="Force a live catalog refresh from the Dataverse Search API, bypassing local 24-hour cache.",
        ),
    ] = False,
    cache_ttl: Annotated[
        int,
        typer.Option(
            "--cache-ttl",
            help="Server dataset catalog cache expiration time in hours (default: 24).",
        ),
    ] = 24,
    retry_errors: Annotated[
        bool,
        typer.Option(
            "--retry-errors",
            help="Force re-harvesting records previously flagged with non-recoverable errors in .manifest.json.",
        ),
    ] = False,
    force_verify: Annotated[
        bool,
        typer.Option(
            "--verify-sha256",
            "--force-download",
            help="Force downloading metadata and verifying SHA-256 for all records, bypassing fast timestamp check.",
        ),
    ] = False,
    all_datasets: Annotated[
        bool,
        typer.Option(
            "--all-datasets",
            "--all",
            "-a",
            help="Harvest all datasets (by default, only datasets containing tabular data files are harvested).",
        ),
    ] = False,
    tabular_only: Annotated[
        bool,
        typer.Option(
            "--tabular",
            "-t",
            help="Harvest only datasets containing rectangular/tabular data files with variables (default behavior).",
        ),
    ] = True,
    api_token: Annotated[
        str | None,
        typer.Option(
            "--api-token",
            "--key",
            "-k",
            help="Dataverse API Token (or set DATAVERSE_API_TOKEN env var) for repositories requiring authentication.",
        ),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option(
            "--json",
            help="Output harvest execution results and summary as JSON.",
        ),
    ] = False,
    output: Annotated[
        str | None,
        typer.Option(
            "--output",
            "-o",
            help="Write harvest execution summary to file instead of console (default: dartfx-dataverse.harvest.json).",
        ),
    ] = None,
):
    """
    Harvest and incrementally sync Dataverse metadata records across servers into local directory structures.
    """
    start_time = time.time()

    if not output_dir:
        env_repo = get_repository_root_from_env()
        if env_repo:
            output_dir = env_repo

    if not output_dir:
        console.print(
            "[bold red]Error: Missing required argument 'OUTPUT_DIR' "
            "(or set DARTFX_DATAVERSE_REPOSITORY_ROOT or DARTFX_DATAVERSE_REPOSITORY env var).[/bold red]"
        )
        console.print(
            "[yellow]Usage: uv run dartfx-dataverse harvest <OUTPUT_DIR> --format <FORMAT> [OPTIONS][/yellow]"
        )
        raise typer.Exit(code=1)

    parsed_formats = normalize_formats(metadata_format)
    if not parsed_formats:
        console.print("[bold red]Error: Missing required option '--format' / '-f'.[/bold red]")
        console.print(
            "[yellow]Usage: uv run dartfx-dataverse harvest <OUTPUT_DIR> --format <FORMAT> [OPTIONS][/yellow]"
        )
        console.print(
            "[yellow]Available formats: croissant, croissant_slim, native, ddi, oai_ddi, schema.org, "
            "datacite, oai_ore, dcterms, or 'all'[/yellow]"
        )
        raise typer.Exit(code=1)

    # Initialize Repository Root File Logger
    timestamp_str = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    log_file_path = output_dir.resolve() / f"harvester-{timestamp_str}.log"
    global file_logger
    file_logger = HarvesterFileLogger(log_file_path)

    file_logger.log("================================================================================")
    file_logger.log("Dataverse Metadata Harvester & Sync Execution Started")
    file_logger.log(f"Execution Log File: {log_file_path}")
    file_logger.log("--------------------------------------------------------------------------------")
    file_logger.log(f"Output Directory: {output_dir.resolve()}")
    file_logger.log(f"Target Server: {server}")
    file_logger.log(f"Target Dataset DOI: {doi if doi else '(None)'}")
    file_logger.log(f"Country Filter: {country if country else '(None)'}")
    file_logger.log(f"Metadata Formats: {', '.join(parsed_formats)}")
    file_logger.log(f"Since Date Filter: {since if since else '(All Time)'}")
    file_logger.log(f"Search Query Filter: {query if query else '(None)'}")
    effective_tabular = False if all_datasets else tabular_only
    file_logger.log(f"Tabular Data Only Filter: {effective_tabular}")
    effective_limit = None if limit == 0 else limit
    file_logger.log(f"Record Limit: {effective_limit if effective_limit is not None else '(Unlimited)'}")
    file_logger.log(f"Catalog Cache: {'Refreshed (forced)' if refresh_catalog else f'Enabled ({cache_ttl}h TTL)'}")
    file_logger.log(
        f"Incremental Verification: {'Full SHA-256 Download' if force_verify else 'Fast Search API Timestamp Match'}"
    )
    file_logger.log(f"Retry Manifest Errors: {retry_errors}")
    file_logger.log(f"Dry Run Mode: {dry_run}")
    file_logger.log(f"Verbose Logging: {verbose}")
    file_logger.log("================================================================================")

    if not json_output:
        console.print(
            Panel.fit(
                "[bold green]Dataverse Metadata Harvester & Sync CLI[/bold green]",
                border_style="cyan",
            )
        )

    # Summary table of execution configuration
    config_table = Table(show_header=False, box=None)
    config_table.add_column("Key", style="bold cyan")
    config_table.add_column("Value", style="yellow")
    config_table.add_row("Repository Root Output", str(output_dir.resolve()))
    config_table.add_row("Execution Log File", str(log_file_path))
    config_table.add_row("Target Server", server)
    config_table.add_row("Target Dataset DOI", doi if doi else "(None)")
    config_table.add_row("Country Filter", country if country else "(None)")
    config_table.add_row("Metadata Formats", ", ".join(parsed_formats))
    config_table.add_row("Since Date Filter", since if since else "(All Time)")
    config_table.add_row("Search Query Filter", query if query else "(None)")
    config_table.add_row("Tabular Data Only Filter", str(effective_tabular))
    config_table.add_row(
        "Record Limit / Server", str(effective_limit) if effective_limit is not None else "(Unlimited)"
    )
    config_table.add_row("Catalog Cache", "Refreshed (forced)" if refresh_catalog else f"Enabled ({cache_ttl}h TTL)")
    config_table.add_row(
        "Incremental Check", "Full SHA-256 Download Verification" if force_verify else "Fast Timestamp Match"
    )
    config_table.add_row("Retry Manifest Errors", str(retry_errors))
    config_table.add_row("Dry Run Mode", str(dry_run))
    config_table.add_row("Verbose Logging", str(verbose))

    if not json_output:
        console.print(config_table)
        console.print()

    # Discover Servers
    installations = get_global_installations(target_server=server, country_filter=country)
    if not installations:
        if json_output:
            empty_result: dict[str, Any] = {
                "platform": "dataverse",
                "status": "failed",
                "timestamp": datetime.now(UTC).isoformat(),
                "duration_seconds": round(time.time() - start_time, 2),
                "dry_run": dry_run,
                "summary": {"datasets": 0, "added": 0, "updated": 0, "unchanged": 0, "deleted": 0, "errors": 1},
                "servers": [],
                "errors": [
                    {
                        "server": server,
                        "pid": "-",
                        "url": None,
                        "format": "-",
                        "error_type": "NoServersFound",
                        "reason": f"No matching Dataverse servers found for given criteria (server='{server}').",
                    }
                ],
                "parameters": {
                    "server": server,
                    "country": country,
                    "doi": doi,
                    "since": since,
                    "query": query,
                    "formats": parsed_formats,
                    "limit": limit,
                    "tabular_only": effective_tabular,
                },
            }
            if output:
                out_str = str(output).strip()
                default_name = "dartfx-dataverse.harvest.json"
                target_name = default_name if out_str.lower() in ("auto", "__auto__", "-") else out_str
                out_p = Path(target_name)
                out_p.parent.mkdir(parents=True, exist_ok=True)
                out_p.write_text(json.dumps(empty_result, indent=2, default=str) + "\n", encoding="utf-8")
            else:
                console.print_json(json.dumps(empty_result, default=str))
            raise typer.Exit(code=1)

        console.print("[bold red]No matching Dataverse servers found for given criteria.[/bold red]")
        raise typer.Exit(code=1)

    if not json_output:
        console.print(f"[bold green]Found {len(installations)} Dataverse server(s) matching criteria.[/bold green]\n")

    overall_stats = {"datasets": 0, "added": 0, "updated": 0, "deleted": 0, "unchanged": 0, "errors": 0}
    summary_rows = []
    all_errors = []

    progress_console = Console(quiet=True) if json_output else console
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        MofNCompleteColumn(),
        TimeRemainingColumn(),
        console=progress_console,
    ) as progress:
        server_task = progress.add_task("[bold cyan]Syncing Servers...", total=len(installations))

        for inst in installations:
            host = inst["hostname"]
            progress.update(server_task, description=f"[bold yellow]Syncing {host}...[/bold yellow]")

            dataset_task = progress.add_task(
                f"  [dim cyan]Querying dataset catalog on {host}...[/dim cyan]", total=1, visible=True
            )

            def on_catalog_progress(
                retrieved_count: int,
                total_count: int,
                server_total: int,
                start: int,
                task_id=dataset_task,
                target_host=host,
                is_tabular=tabular_only,
            ):
                if total_count > 0 or server_total > 0:
                    if is_tabular:
                        display_total = server_total
                        display_done = min(start, server_total)
                        desc = (
                            f"  [cyan]Cataloging {target_host}: {retrieved_count:,} datasets "
                            f"({display_done:,}/{display_total:,} items indexed)[/cyan]"
                        )
                        progress.update(
                            task_id,
                            total=display_total,
                            completed=display_done,
                            description=desc,
                            visible=True,
                        )
                    else:
                        desc = f"  [cyan]Cataloging {target_host}: {retrieved_count:,}/{total_count:,} datasets[/cyan]"
                        progress.update(
                            task_id,
                            total=total_count,
                            completed=retrieved_count,
                            description=desc,
                            visible=True,
                        )

            def on_progress(
                current: int,
                total: int,
                pid: str,
                _fmt: str,
                meta: dict | None = None,
                task_id=dataset_task,
            ):
                if total > 0:
                    dataset_name = (meta.get("name") if meta else None) or pid
                    clean_name = dataset_name.strip() if dataset_name else pid
                    display_name = (clean_name[:42] + "...") if len(clean_name) > 45 else clean_name
                    progress.update(
                        task_id,
                        total=total,
                        completed=current - 1,
                        description=f"  [cyan]Processing {display_name}[/cyan]",
                        visible=True,
                    )

            try:
                if api_token:
                    save_server_token(host, api_token, output_dir)
                harvester = ServerHarvester(host, output_dir)
                stats = harvester.sync(
                    query=query,
                    since_date=since,
                    dry_run=dry_run,
                    limit=effective_limit,
                    metadata_formats=parsed_formats,
                    verbose=verbose,
                    target_doi=doi,
                    refresh_catalog=refresh_catalog,
                    cache_ttl_hours=cache_ttl,
                    retry_errors=retry_errors,
                    force_verify=force_verify,
                    tabular_only=tabular_only,
                    api_token=api_token,
                    progress_callback=on_progress,
                    catalog_progress_callback=on_catalog_progress,
                )
            except Exception as e:
                stats = {
                    "datasets": [],
                    "added": [],
                    "updated": [],
                    "deleted": [],
                    "unchanged": [],
                    "errors": [{"key": host, "pid": host, "format": "-", "reason": str(e)}],
                }

            num_datasets = len(stats.get("datasets", []))
            num_added = len(stats["added"])
            num_updated = len(stats["updated"])
            num_unchanged = len(stats.get("unchanged", []))
            num_deleted = len(stats["deleted"])
            num_errors = len(stats["errors"])

            overall_stats["datasets"] += num_datasets
            overall_stats["added"] += num_added
            overall_stats["updated"] += num_updated
            overall_stats["unchanged"] += num_unchanged
            overall_stats["deleted"] += num_deleted
            overall_stats["errors"] += num_errors

            all_errors.extend(stats.get("errors", []))

            summary_rows.append(
                (host, inst["country"], num_datasets, num_added, num_updated, num_unchanged, num_deleted, num_errors)
            )
            total_cnt = int(progress.tasks[dataset_task].total or 1)
            progress.update(dataset_task, completed=max(1, total_cnt), visible=False)
            progress.advance(server_task)

    duration_sec = round(time.time() - start_time, 2)
    has_successes = (overall_stats["added"] + overall_stats["updated"] + overall_stats["unchanged"]) > 0
    if overall_stats["errors"] == 0:
        overall_status = "success"
    elif has_successes:
        overall_status = "partial_success"
    else:
        overall_status = "failed"

    servers_list: list[dict[str, Any]] = []
    for host, country_name, datasets_cnt, added, updated, unchanged, deleted, errors in summary_rows:
        server_url = f"https://{host}" if not host.startswith("http") else host
        servers_list.append(
            {
                "hostname": host,
                "url": server_url,
                "country": country_name or "Global",
                "datasets": datasets_cnt,
                "added": added,
                "updated": updated,
                "unchanged": unchanged,
                "deleted": deleted,
                "errors": errors,
            }
        )

    errors_list: list[dict[str, Any]] = []
    for err in all_errors:
        if isinstance(err, dict):
            pid_raw = err.get("pid") or err.get("key", "Unknown")
            fmt_display = err.get("format", "-")
            reason_display = err.get("reason", "Unknown error")
            err_server = err.get("server") or (pid_raw.split(" (")[0] if " (" in str(pid_raw) else None)
            dataset_url = str(err.get("url")) if err.get("url") else format_dataset_url(pid_raw, host=err_server)
        else:
            pid_raw = str(err)
            fmt_display = "-"
            reason_display = "Error occurred"
            err_server = None
            dataset_url = format_dataset_url(pid_raw)

        errors_list.append(
            {
                "server": err_server,
                "pid": pid_raw,
                "url": dataset_url,
                "format": fmt_display,
                "error_type": classify_harvest_error(reason_display),
                "reason": reason_display,
            }
        )

    harvest_result: dict[str, Any] = {
        "platform": "dataverse",
        "status": overall_status,
        "timestamp": datetime.now(UTC).isoformat(),
        "duration_seconds": duration_sec,
        "dry_run": dry_run,
        "summary": {
            "datasets": overall_stats["datasets"],
            "added": overall_stats["added"],
            "updated": overall_stats["updated"],
            "unchanged": overall_stats["unchanged"],
            "deleted": overall_stats["deleted"],
            "errors": overall_stats["errors"],
        },
        "servers": servers_list,
        "errors": errors_list,
        "parameters": {
            "server": server,
            "country": country,
            "doi": doi,
            "since": since,
            "query": query,
            "formats": parsed_formats,
            "limit": limit,
            "tabular_only": effective_tabular,
        },
    }

    if output:
        out_str = str(output).strip()
        out_path = Path("dartfx-dataverse.harvest.json" if out_str.lower() in ("auto", "__auto__", "-") else out_str)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(harvest_result, indent=2, default=str) + "\n", encoding="utf-8")
        if not json_output:
            console.print(f"[bold green]✓ Harvest summary saved to:[/] {out_path}")

    if json_output:
        if not output:
            console.print_json(json.dumps(harvest_result, default=str))
        file_logger.log("Harvesting process completed.")
        return harvest_result

    # Display final sync summary table
    console.print("\n[bold green]================ Sync Summary Report ================[/bold green]\n")
    results_table = Table(show_header=True, header_style="bold magenta")
    results_table.add_column("Dataverse Server", style="cyan")
    results_table.add_column("Country", style="dim")
    results_table.add_column("Datasets", style="bold yellow", justify="right")
    results_table.add_column("Files Added (+)", style="green", justify="right")
    results_table.add_column("Files Updated (Δ)", style="yellow", justify="right")
    results_table.add_column("Files Unchanged (=)", style="dim cyan", justify="right")
    results_table.add_column("Files Deleted (-)", style="red", justify="right")
    results_table.add_column("Errors (!)", style="bold red", justify="right")

    file_logger.log("================ Sync Summary Report ================")
    for host, country_name, datasets_cnt, added, updated, unchanged, deleted, errors in summary_rows:
        server_url = f"https://{host}" if not host.startswith("http") else host
        clickable_host = f"[link={server_url}]{host}[/link]"
        results_table.add_row(
            clickable_host,
            country_name or "Global",
            str(datasets_cnt),
            str(added),
            str(updated),
            str(unchanged),
            str(deleted),
            str(errors),
        )
        file_logger.log(
            f"Server: {host} ({country_name or 'Global'}) | Datasets: {datasets_cnt} | Files Added: {added} | "
            f"Files Updated: {updated} | Files Unchanged: {unchanged} | Files Deleted: {deleted} | Errors: {errors}"
        )

    console.print(results_table)

    summary_panel_text = (
        f"[bold cyan]Datasets Processed: {overall_stats['datasets']}[/bold cyan]\n"
        f"[bold green]Files Added (+): {overall_stats['added']}[/bold green]  |  "
        f"[bold yellow]Files Updated (Δ): {overall_stats['updated']}[/bold yellow]  |  "
        f"[dim cyan]Files Unchanged (=): {overall_stats['unchanged']}[/dim cyan]  |  "
        f"[bold red]Files Deleted (-): {overall_stats['deleted']}[/bold red]  |  "
        f"[bold red]Total Errors (!): {overall_stats['errors']}[/bold red]"
    )

    console.print(
        Panel(
            summary_panel_text,
            title="[bold]Harvest Completed[/bold]",
            border_style="green" if overall_stats["errors"] == 0 else "yellow",
        )
    )
    file_logger.log(
        f"Datasets Processed: {overall_stats['datasets']} | Total Added (+): {overall_stats['added']} | "
        f"Total Updated (Δ): {overall_stats['updated']} | Total Unchanged (=): {overall_stats['unchanged']} | "
        f"Total Deleted (-): {overall_stats['deleted']} | Total Errors (!): {overall_stats['errors']}"
    )

    # Print error reports if errors occurred
    if all_errors:
        console.print(f"\n[bold red]==== Harvesting Errors Report ({len(all_errors)} Failed) ====[/bold red]\n")

        # 1. Error Type Breakdown Summary Table
        type_counts: dict[str, int] = {}
        for err in all_errors:
            reason_str = err.get("reason", "") if isinstance(err, dict) else str(err)
            etype = classify_harvest_error(reason_str)
            type_counts[etype] = type_counts.get(etype, 0) + 1

        sum_err_table = Table(
            title="Harvest Errors: Summary by Error Type",
            header_style="bold red",
            show_header=True,
        )
        sum_err_table.add_column("Error Category / Type", style="cyan", no_wrap=False)
        sum_err_table.add_column("Count", justify="right", style="bold red")
        sum_err_table.add_column("% of Total", justify="right", style="yellow")

        for etype, count in sorted(type_counts.items(), key=lambda x: x[1], reverse=True):
            pct = f"{(count / len(all_errors)) * 100:.1f}%"
            sum_err_table.add_row(etype, str(count), pct)

        console.print(sum_err_table)
        console.print()

        # 2. Detailed Error Table
        err_table = Table(title="Failed Records Details", show_header=True, header_style="bold yellow")
        err_table.add_column("Dataset PID / Record", style="cyan", no_wrap=True)
        err_table.add_column("Format", style="yellow", justify="center", no_wrap=True)
        err_table.add_column("Error Category", style="magenta")
        err_table.add_column("Error Reason / Details", style="bold red", no_wrap=False)

        file_logger.log(f"==== Harvesting Errors Report ({len(all_errors)} Failed) ====")

        for err in all_errors:
            dataset_url: str | None = None
            if isinstance(err, dict):
                pid_raw = err.get("pid") or err.get("key", "Unknown")
                fmt_display = err.get("format", "-")
                reason_display = err.get("reason", "Unknown error")
                err_server = err.get("server") or (pid_raw.split(" (")[0] if " (" in str(pid_raw) else None)
                dataset_url = str(err.get("url")) if err.get("url") else format_dataset_url(pid_raw, host=err_server)
            else:
                pid_raw = str(err)
                fmt_display = "-"
                reason_display = "Error occurred"
                dataset_url = format_dataset_url(pid_raw)

            cat_display = classify_harvest_error(reason_display)
            pid_display = (
                f"[link={dataset_url}]{pid_raw}[/link]" if dataset_url and pid_raw != "Unknown" else str(pid_raw)
            )
            err_table.add_row(pid_display, fmt_display, cat_display, reason_display)
            file_logger.log(
                f"PID: {pid_raw} | Format: {fmt_display} | Category: {cat_display} | Reason: {reason_display}",
                level="ERROR",
            )

        console.print(err_table)
        console.print()

    file_logger.log("Harvesting process completed.")
    return harvest_result


@app.command(name="errors")
def harvest_errors_command(
    repo_dir: Annotated[
        Path | None,
        typer.Argument(
            help=(
                "Repository root directory or server directory "
                "(defaults to DARTFX_DATAVERSE_REPOSITORY_ROOT, DARTFX_DATAVERSE_REPOSITORY, or ./)."
            ),
        ),
    ] = None,
    server: Annotated[
        str,
        typer.Option(
            "--server",
            "-s",
            envvar="DATAVERSE_SERVER",
            help="Filter error report by target server hostname (or ALL).",
        ),
    ] = "ALL",
    format: Annotated[
        str,
        typer.Option(
            "--format",
            "-f",
            help="Output format: table (default), json, or csv.",
        ),
    ] = "table",
    by_format: Annotated[
        bool,
        typer.Option(
            "--by-format",
            help="Breakdown error counts in a matrix by metadata format.",
        ),
    ] = False,
    by_server: Annotated[
        bool,
        typer.Option(
            "--by-server",
            help="Breakdown error counts by server repository.",
        ),
    ] = False,
    details: Annotated[
        bool,
        typer.Option(
            "--details",
            "-d",
            help="Show individual failed dataset PIDs and reasons.",
        ),
    ] = False,
) -> None:
    """Analyze and report counts per harvest error type from repository manifests."""
    analysis = analyze_harvest_errors(repo_dir=repo_dir, server=server)

    fmt_lower = format.strip().lower()
    if fmt_lower == "json":
        console.print_json(json.dumps(analysis, indent=2))
        return

    if fmt_lower == "csv":
        import csv
        import sys

        writer = csv.writer(sys.stdout)
        if details:
            writer.writerow(["server", "pid", "format", "error_type", "failed_at", "reason"])
            for rec in analysis.get("records", []):
                writer.writerow(
                    [
                        rec.get("server", ""),
                        rec.get("pid", ""),
                        rec.get("format", ""),
                        rec.get("error_type", ""),
                        rec.get("failed_at", ""),
                        rec.get("reason", ""),
                    ]
                )
        elif by_server:
            writer.writerow(["server", "error_count", "percentage"])
            tot = analysis.get("total_errors", 1)
            for srv, cnt in analysis.get("by_server", {}).items():
                writer.writerow([srv, cnt, f"{(cnt / tot) * 100:.1f}%"])
        else:
            writer.writerow(["error_type", "count", "percentage"])
            tot = analysis.get("total_errors", 1)
            for etype, cnt in analysis.get("by_type", {}).items():
                writer.writerow([etype, cnt, f"{(cnt / tot) * 100:.1f}%"])
        return

    render_harvest_errors(
        analysis=analysis,
        by_format=by_format,
        by_server=by_server,
        details=details,
        console_out=console,
    )


if __name__ == "__main__":
    app()
