# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.7.1] - 2026-12-19

### Fixed
- Widened `DataverseServer.session` to accept `requests_cache.OriginalSession` so Pydantic validation never fails when `requests-cache` patches/unpatches `requests.Session`.
- Switched `DataverseServer.check_health()` to thread-safe `create_uncached_session()` and added a regression test in `tests/test_health.py`.

## [0.7.0] - 2026-12-19

### Added

- **Harmonized Server Health Probing (`DataverseServer.check_health`)**: Added `check_health(level="health", timeout=10.0) -> ServerHealthReport` and `is_healthy()` backed by `dartfx-utils` (`dartfx.utils.health` and `dartfx.utils.network`) with `requests-cache` bypass, `X-Dataverse-key` forwarding, AIA intermediate CA repair, WAF/bot/parked-domain diagnostics, and TLS/availability reporting. Added `dartfx-utils` dependency and `tests/test_health.py`.
- **Configurable DDI-Codebook Version**: Added `codebook_version: str = "2.6"` parameter to `DataverseDataset.get_ddi_codebook()` with `lxml` pretty-printing fallback for upstream XML.

## [0.6.1] - 2026-12-16

### Fixed

- **Dataverse CDIF `WebAPI` Distribution Labels**: Updated `DataverseCdifGenerator` to pass `api_service_type="Dataverse REST API"` and `api_endpoint_name="Dataverse Dataset JSON Endpoint"` to `DdiCodebookCdifConverter` instead of inheriting NADA defaults.

## [0.6.0] - 2026-12-12

### Added

- **High-Level `DataverseDataset` Model** (`dartfx.dataverse.dataset`): Wraps Dataverse persistent-ID datasets with lazy native JSON loading, upstream exporter helpers (`ddi`, `schema.org`, `croissant`), tabular file detection, optional DDI XML variable enrichment, Croissant (`crosswalk`, `ddi`, `native`, `auto`), DDI-Codebook (`xml`, `json`, `auto`), DDI-CDI with allocation stats, DCAT, CDIF 2.0, FAIR metadata, Markdown, and Jinja2 client code snippet templates (`python-dataverse`, `python-requests`, `r-dataverse`, `curl`).
- **Core-Block Dataverse JSON Parser & IR Mapper** (`dartfx.dataverse.dv_json`): Parses Native API envelopes, `dataverse_json` exports, and bare `datasetVersion` dicts covering core `citation`, `geospatial`, and `socialscience` metadata blocks plus files/license/terms into `CodebookMetadata` and `FairMetadataIR` (excluding additional domain-specific blocks).
- **Crosswalk Plugin** (`dartfx.dataverse.crosswalk` & `data/dataverse_crosswalk.yaml`): Registered via `dartfx.crosswalk.readers` and `dartfx.crosswalk.mappings` entry points as `dataverse@6.0`.
- **DCAT & CDIF 2.0 Generators**: Added `DataverseDcatGenerator` (`dartfx.dataverse.dcat`) and `DataverseCdifGenerator` (`dartfx.dataverse.cdif`), including `build_from_search_results()` for Dataverse `/api/search` responses.
- **Bundled Static Servers Registry**: Added `src/dartfx/dataverse/data/servers.yaml` and `get_known_servers()` to avoid live GitHub HTTP calls during API startup.
- **Collection Helpers & Auth Cache Safety**: Added `DataverseServer.get_dataverse()` / `get_dataverse_contents()` and uncached `requests.Session` usage when an explicit per-request `api_key` is passed.

## [0.5.2] - 2026-11-03

### Added

- Support for `DARTFX_DATAVERSE_REPOSITORY_ROOT` environment variable for specifying local repository storage root across harvester and CLI commands.
- **Adaptive Two-Tier User-Agent Failover & WAF Recovery**:
  - Implemented `smart_request` with adaptive failover between standard API client profile (`dartfx-dataverse/{version} (DataverseClient; ...)`) and desktop browser profile (`Mozilla/5.0 ... Chrome/...`).
  - Added `is_waf_or_bot_challenge_response` to detect anti-scraper interstitials (Anubis Proof-of-Work, Cloudflare challenges, AWS WAF) and automatically retry using the complementary identity.
  - Runtime per-host User-Agent preference caching (`_HOST_USER_AGENT_PREFERENCE`) to prevent repeat failover overhead on subsequent dataset harvesting queries.
  - Added detection for Anubis anti-scraping gateway challenge pages in harvest error classification.

## [0.5.1] - 2026-10-26

### Added

- **Machine-Actionable Standardized JSON Output & CLI Parity**:
  - Added `list` command alias for `installations` with `--json`, `--markdown`/`--md`, and `-o`/`--output` support.
  - Standardized `installations`/`list` JSON schema across toolkits (`platform="dataverse"`, `hostname`, `url`, `country`, `country_code`).
  - Added standard `platform: "dataverse"` property to `stats` JSON records.
  - Standardized `harvest` JSON envelope (`--json`, `-o`/`--output`) across Dataverse, NADA, and CKAN, emitting machine-actionable summary counts (`datasets`, `added`, `updated`, `deleted`, `unchanged`, `errors`), server-level progress breakdown, error manifests, and harvest parameters.
  - Added `--json` flag to `errors` command for pipeline introspection.
- **Authority Information Access (AIA) Intermediate CA Certificate Chasing**:
  - Implemented `resolve_aia_intermediate_ca` to detect incomplete TLS certificate chains, inspect peer DER certificates for AIA CA Issuers HTTP endpoints, download missing intermediate CA certificates, and construct augmented PEM bundles merged with `certifi`.
  - Added intermediate bundle caching via `get_ca_bundle_for_host` in `~/.cache/dartfx/dataverse/ca_bundles/<host>.pem`.
  - Automatic SSL recovery in `DataverseServer.request()` and `fetch_server_stats()` with fallback to cached/fetched CA bundles before falling back to HTTP.
  - Added AIA certificate repair diagnostic indicator in `dartfx-dataverse info` CLI output and "Online (AIA Fixed)" status in statistics tables.
- **Multi-Format Statistics Export & Enhanced Sorting** (`dartfx-dataverse stats`):
  - Added `--format` (`-f`) option with support for `table` (default), `json`, `markdown`/`md`, and `csv`.
  - Added `--json` and `--markdown`/`--md` shorthand flags for rapid command-line redirection.
  - Added `--output` (`-o`) option to write statistics directly to disk, with automatic filename resolution (`dartfx-dataverse.stats.<ext>`) when supplied bare or as `AUTO`.
  - Added configurable sorting with `--sort` (`name`, `datasets`, `files`, `tabular`, `country`, `latency`, `status`), with `--desc` and `--asc` direction overrides.
  - Added summary caption to Rich terminal tables and Markdown output detailing total accessible, restricted, and offline/inactive servers and aggregate datasets indexed.
- **Tri-State Availability Classification**:
  - Added `classify_server_availability` categorizing Dataverse installations into `accessible` (operational catalog), `restricted` (HTTP 401/403 or authentication required), and `offline` (unreachable or hard connection failure).
- **CLI & Usability Refinements**:
  - Standardized User-Agent header with browser compatibility token and environment variable overrides (`DATAVERSE_USER_AGENT`, `DARTFX_DATAVERSE_USER_AGENT`).
  - Added Markdown output format to `dartfx-dataverse installations`.
  - Updated fast performance latency badge to `[bold green]🟢⚡ {lat:.1f}s[/bold green]`.
  - Enhanced smart dash sanitizer `_normalize_smart_dashes` to normalize bare `-o` and `--output` flags into `--output=AUTO`.

## [0.5.0] - 2026-10-05

### Added

- **First-Class Metadata Harvester & Sync Subsystem** (`dartfx-dataverse harvest`):
  - Fixed deletion logic to protect previously harvested datasets when running with `--limit`, `--query`, `--since`, or `--doi` filters (only prune deletions during full, unconstrained server syncs).
  - Enhanced Sync Summary Report table and completion panel to explicitly report **Datasets** processed alongside **Files Added / Updated / Unchanged / Deleted**.
  - Added `harvest` command for incremental, hash-verified downloading of datasets and multiple metadata formats (`croissant`, `croissant_slim`, `native`, `ddi`, `oai_ddi`, `schema.org`, `datacite`, `oai_ore`, `dcterms`).
  - Added first-class support for `oai_ddi` (`.oai-ddi.xml`), `croissant_slim` (`.croissant-slim.json`), `oai_ore` (`.ore.json`), and `dcterms` (`.dcterms.xml`) formats, expanding total supported export formats to 9 standards.
  - Added `stats` command with live and 24-hour cached global repository statistics (datasets, total files, tabular files, tabular %, server version).
  - Added granular error classification engine (`classify_harvest_error`, `analyze_harvest_errors`, `render_harvest_errors`) with dedicated categories for Dataverse Server Export Failures, Restricted Datasets (Authentication Required), generic HTTP 403 Forbidden, and WAF / Bot Protection challenges.
  - Enhanced HTTP error reason extraction (`_extract_http_error_reason`) across all metadata format exporters to parse structured JSON error messages returned by Dataverse APIs.
  - Fast timestamp matching and SHA-256 integrity verification via `.manifest.json`.
  - Local catalog and statistics 24-hour caching (`.catalog_cache.json` and `.stats_cache.json`) with `--refresh-catalog` (`-r`) and `--cache-ttl` options.
  - Per-server API token resolution via `.api_token` and `.dataverse_tokens.json`.
  - Support for multi-format harvesting (`--format all` or comma-separated lists).
  - Upfront server export format capability probing (`/api/info/exportFormats` via `fetch_server_export_formats` and `is_format_supported_on_server`) to automatically skip uninstalled exporter formats before making dataset requests, preventing mass HTTP 403 errors on unsupported formats.
  - Single-notice reporting and auto-skipping for unsupported format exporters on remote servers.
- **Reconciliation & Unification of Server Installations & Harvester Registry**:
  - Reconciled `ServerInstallation` model and Harvester registry into a unified, type-safe architecture.
  - Enhanced `ServerInstallation` model with ISO 3166-1 Alpha-2 `country_code` auto-derivation, `about_url`, `dv_hub_id`, and `clean_hostname`/`url` helper properties.
  - Centralized and expanded ISO country crosswalk (`COUNTRY_TO_ISO2`, `get_iso2_code`, `matches_country`) to cover all worldwide installations and standard ISO 3166-1 Alpha-2 codes (e.g. Slovenia `SI`, Botswana `BW`, Croatia `HR`, Hong Kong `HK`, Taiwan `TW`, Ukraine `UA`, Iceland `IS`, Ecuador `EC`, Luxembourg `LU`, Uruguay `UY`).
  - Upgraded `fetch_dataverse_installations` with timeout resilience, country filtering, hostname targeting, and fallback synthesis for unlisted/private servers.
  - Refactored `harvester.py`'s `get_global_installations` and `fetch_raw_installations` to delegate directly to the unified `fetch_dataverse_installations` engine.
  - Enhanced `dartfx-dataverse installations` and `dartfx-dataverse search` CLI commands with active clickable hyperlink URLs in terminal tables (`Name/Title` and `Identifier`), and included the `url` column in CSV exports.
- **Environment & Configuration Management**:
  - Added environment variable to define the local root storage repository directory for harvested datasets and cache.
  - Standardized remote server host resolution via .
  - Added automatic discovery and loading using .
- **Harvesting Usability Enhancements**:
  - Set default harvesting record limit to datasets per server (pass for unlimited).
  - Enabled tabular dataset filtering by default (pass to harvest all datasets).
  - Added column to table with compact semantic version formatting.
  - Normalized long repository version strings with commit hashes and build metadata (e.g. `v1.3.1-bfb997c0ad...`) to clean semantic version format (`vN.N.N`) in `stats` table.
  - Added live progress bar updates during the initial dataset catalog pagination phase (`Cataloging host: X datasets (Y/Z items indexed)`), providing real-time feedback during large catalog scans.
  - Ensured deterministic maximum timestamp aggregation across multi-file datasets and broadened non-recoverable error caching (HTTP 401/403/422/501, syntax/parse errors) to eliminate latency on consecutive sync runs.
  - Refined format unsupported detection to ensure individual dataset permissions (`HTTP 403 Forbidden` / restricted datasets) do not falsely trigger server-wide format skipping.
  - Deferred local server directory creation and added empty directory cleanup to prevent creating orphan folders when harvesting non-existent or unreachable servers.
  - Multi-threaded concurrent repository statistics fetching via `ThreadPoolExecutor` and comprehensive 24-hour error/offline status caching in `.stats_cache.json` for sub-second subsequent `stats` runs.
  - Added configurable `--timeout` / `-t` option to `dartfx-dataverse stats` and parallelized sub-queries (files and tabular counts) to accelerate queries on slow servers.
  - Added dedicated `Response` column to `dartfx-dataverse stats` table featuring color-coded performance tier badges (`⚡ <3s Fast`, `🟢 3–8s Normal`, `🟡 8–15s Moderate`, `🔴 >15s Degraded`).
  - Fine-grained SSL error classification distinguishing incomplete certificate chains (`SSL: Missing Intermediate CA / Incomplete Chain`), expired certificates, hostname mismatches, and self-signed certificates.
  - Active clickable hyperlink URLs for `Dataset PID / Record` in error detail tables (`Failed Records Details` and `dartfx-dataverse errors --details`), linking directly to the dataset resource landing page, with `url` column support in CSV exports.
  - Streamlined CLI by removing redundant `--stats` and `--list-servers` options from `dartfx-dataverse harvest` in favor of dedicated top-level `dartfx-dataverse stats` and `dartfx-dataverse installations` commands.
  - Robust edge gateway User-Agent header for bypassing WAF/bot challenge interstitials on Dataverse repositories.
- **Documentation, Tooling & Tests**:
  - Comprehensive user guide for Harvester in Sphinx documentation (`docs/source/harvester.md`).
  - Added documentation explaining multi-tabular dataset export behavior, dataset-level packaging granularity, and cross-standard representation (Croissant, DDI, Schema.org, Native JSON, DataCite).
  - Added API documentation reference for `harvester` in Sphinx.
  - Upgraded static type checking infrastructure from Mypy to Pyrefly (v1.0.0+), including pre-commit hooks, Hatch environment scripts, CI workflows, and documentation.
  - Extensive unit test suite covering token resolution, manifest persistence, error classification, stats caching, latency formatting, active URL generation, and limit normalization (49 tests passing).

## [0.1.0] - 2026-03-11

### Added

- Initial release of toolkit.
- class for API interactions.
- model for Dataverse installations.
- model for advanced search API.
- Support for Worldwide Dataverse installations discovery.
- integration for improved performance.
- Sphinx documentation with detailed guides and API reference.
- Strict Pydantic V2 integration for all core models.
- Convenience and methods.
- Typer-based Command Line Interface () with Table, JSON, and CSV support.

### Changed

- Refactored to inherit from .
- Improved type safety across the entire package.
- Updated Mypy configuration for strict type checking.

### Fixed

- Module collision issues in Mypy checks.
- Invalid method references in documentation.
