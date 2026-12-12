import json
from pathlib import Path

from dartfx.dataverse.harvester import (
    ServerHarvester,
    get_dataset_metadata_path,
    is_non_recoverable_error,
    normalize_doi,
    normalize_formats,
    resolve_server_token,
    sanitize_pid,
    save_server_token,
)


def test_normalize_doi():
    assert normalize_doi("doi:10.1234/test") == "doi:10.1234/test"
    assert normalize_doi("doi_10.1234_test") == "doi:10.1234/test"
    assert normalize_doi("10.1234/test") == "doi:10.1234/test"
    assert normalize_doi("hdl:10.1234/test") == "hdl:10.1234/test"


def test_normalize_formats():
    assert normalize_formats("croissant") == ["croissant"]
    assert normalize_formats("croissant,native,ddi") == ["croissant", "native", "ddi"]
    assert normalize_formats("all") == [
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
    assert normalize_formats("schemaorg") == ["schema.org"]
    assert normalize_formats("oai-ddi") == ["oai_ddi"]
    assert normalize_formats("oai_ddi") == ["oai_ddi"]
    assert normalize_formats("croissant-slim") == ["croissant_slim"]
    assert normalize_formats("croissantslim") == ["croissant_slim"]
    assert normalize_formats("oai-ore") == ["oai_ore"]
    assert normalize_formats("ore") == ["oai_ore"]
    assert normalize_formats("oaiore") == ["oai_ore"]
    assert normalize_formats("dcterms") == ["dcterms"]
    assert normalize_formats("dc") == ["dcterms"]
    assert normalize_formats("dublin_core") == ["dcterms"]
    assert normalize_formats("oai_dc") == ["dcterms"]
    assert normalize_formats("oai-dc") == ["dcterms"]
    assert normalize_formats(None) == []


def test_sanitize_pid():
    assert sanitize_pid("doi:10.5683/SP3/TEST") == "doi_10.5683_SP3_TEST"


def test_get_dataset_metadata_path(tmp_path):
    server_dir = tmp_path / "dataverse.test"
    meta_path, rel_path = get_dataset_metadata_path(server_dir, "doi:10.1234/foo", ".croissant.json")
    assert rel_path == "doi_10.1234_foo/metadata/croissant.json"
    assert meta_path == server_dir / "doi_10.1234_foo" / "metadata" / "croissant.json"


def test_is_non_recoverable_error():
    assert is_non_recoverable_error("Croissant exception: validation failed") is True
    assert is_non_recoverable_error("HTTP 404") is True
    assert is_non_recoverable_error("HTTP 400") is True
    assert is_non_recoverable_error("HTTP 500") is False
    assert is_non_recoverable_error("Connection timed out") is False


def test_token_persistence_and_resolution(tmp_path, monkeypatch):
    test_host = "dataverse.unc.edu"

    # 1. No token initially
    assert resolve_server_token(test_host, repo_root=tmp_path) is None

    # 2. Save token
    save_server_token(test_host, "test-token-12345", repo_root=tmp_path)

    # 3. Resolve from server directory and central json
    assert resolve_server_token(test_host, repo_root=tmp_path) == "test-token-12345"

    # 4. Explicit token override
    assert resolve_server_token(test_host, repo_root=tmp_path, explicit_token="override-token") == "override-token"

    # 5. Environment variable resolution
    monkeypatch.setenv("DATAVERSE_API_TOKEN_DATAVERSE_UNC_EDU", "env-token-xyz")
    # Without repo_root pointing to saved files, env var is used
    assert resolve_server_token(test_host, repo_root=tmp_path / "empty") == "env-token-xyz"


def test_server_harvester_manifest(tmp_path):
    harvester = ServerHarvester("test.dataverse.org", tmp_path)
    assert harvester.manifest_file.exists() is False

    # Save dummy record
    harvester.manifest["records"]["doi:10.1/test::croissant"] = {
        "global_id": "doi:10.1/test",
        "format": "croissant",
        "sha256": "abcd1234efgh",
        "updated_at": "2026-01-01T00:00:00Z",
    }
    harvester._save_manifest()

    # Reload and verify
    reloaded = ServerHarvester("test.dataverse.org", tmp_path)
    assert "doi:10.1/test::croissant" in reloaded.manifest["records"]


def test_token_resolution_with_repository_env(tmp_path, monkeypatch):
    test_host = "dataverse.unc.edu"
    monkeypatch.delenv("DARTFX_DATAVERSE_REPOSITORY_ROOT", raising=False)
    monkeypatch.setenv("DARTFX_DATAVERSE_REPOSITORY", str(tmp_path))
    save_server_token(test_host, "saved-token-999", repo_root=tmp_path)
    # resolve without passing repo_root explicitly
    assert resolve_server_token(test_host) == "saved-token-999"


def test_token_resolution_with_repository_root_env(tmp_path, monkeypatch):
    test_host = "dataverse.unc.edu"
    monkeypatch.delenv("DARTFX_DATAVERSE_REPOSITORY", raising=False)
    monkeypatch.setenv("DARTFX_DATAVERSE_REPOSITORY_ROOT", str(tmp_path))
    save_server_token(test_host, "saved-token-888", repo_root=tmp_path)
    # resolve without passing repo_root explicitly
    assert resolve_server_token(test_host) == "saved-token-888"


def test_get_repository_root_from_env(monkeypatch):
    from dartfx.dataverse.harvester import get_repository_root_from_env

    # 1. When none are set
    monkeypatch.delenv("DARTFX_DATAVERSE_REPOSITORY_ROOT", raising=False)
    monkeypatch.delenv("DARTFX_DATAVERSE_REPOSITORY", raising=False)
    monkeypatch.delenv("DATAVERSE_REPOSITORY", raising=False)
    assert get_repository_root_from_env() is None

    # 2. DATAVERSE_REPOSITORY fallback
    monkeypatch.setenv("DATAVERSE_REPOSITORY", "/path/fallback")
    assert get_repository_root_from_env() == Path("/path/fallback")

    # 3. DARTFX_DATAVERSE_REPOSITORY priority over DATAVERSE_REPOSITORY
    monkeypatch.setenv("DARTFX_DATAVERSE_REPOSITORY", "/path/repo")
    assert get_repository_root_from_env() == Path("/path/repo")

    # 4. DARTFX_DATAVERSE_REPOSITORY_ROOT priority over DARTFX_DATAVERSE_REPOSITORY
    monkeypatch.setenv("DARTFX_DATAVERSE_REPOSITORY_ROOT", "/path/root")
    assert get_repository_root_from_env() == Path("/path/root")


def test_fetch_server_stats_caching(tmp_path):
    import json
    from datetime import UTC, datetime

    from dartfx.dataverse.harvester import fetch_server_stats

    # Create dummy cache file
    server = "cached.dataverse.org"
    server_dir = tmp_path / server
    server_dir.mkdir(parents=True)
    cache_file = server_dir / ".stats_cache.json"
    with open(cache_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "server": server,
                "cached_at": datetime.now(UTC).isoformat(),
                "query": "*",
                "datasets": 100,
                "files": 500,
                "tabular_files": 50,
                "is_dataverse": True,
                "version": "6.10",
                "error": None,
            },
            f,
        )

    # Fetch with repo_root pointing to tmp_path
    res = fetch_server_stats(server, repo_root=tmp_path, cache_ttl_hours=100.0)
    assert res.get("cached") is True
    assert res.get("datasets") == 100
    assert res.get("version") == "6.10"


def test_limit_normalization():
    from dartfx.dataverse.harvester import fetch_active_datasets

    # Test caching behavior with limit=0 (unlimited)
    res_0 = fetch_active_datasets("mock.host", limit=0, cache_ttl_hours=0.0)
    assert isinstance(res_0, dict)

    res_100 = fetch_active_datasets("mock.host", limit=100, cache_ttl_hours=0.0)
    assert isinstance(res_100, dict)


def test_is_format_unsupported_error():
    from dartfx.dataverse.harvester import is_format_unsupported_error

    assert is_format_unsupported_error("Croissant export not supported on server (HTTP 404)") is True
    assert is_format_unsupported_error("pyDataverse Croissant module not found") is True
    assert is_format_unsupported_error("Unsupported format") is True
    assert is_format_unsupported_error("HTTP 403: Forbidden (dataset restricted)") is False
    assert is_format_unsupported_error("HTTP 401: Unauthorized") is False
    assert is_format_unsupported_error("Croissant validation: missing field") is False
    assert is_format_unsupported_error("Connection timeout") is False
    assert is_format_unsupported_error(None) is False


def test_tabular_default():
    # Test that default tabular_only is True
    import inspect

    from dartfx.dataverse.harvester import fetch_active_datasets

    sig = inspect.signature(fetch_active_datasets)
    assert sig.parameters["tabular_only"].default is True


def test_classify_harvest_error():
    from dartfx.dataverse.harvester import classify_harvest_error

    # 1. Croissant checksum error
    assert (
        classify_harvest_error("Croissant exception: FileObject(foo.zip) defined: ['md5', 'sha256']")
        == "Croissant Validation: Missing Checksum (md5/sha256)"
    )
    # 2. Croissant schema/mandatory error
    assert (
        classify_harvest_error("Croissant exception: Mandatory property missing")
        == "Croissant Validation: Missing Mandatory Field"
    )
    assert (
        classify_harvest_error("pyDataverse Croissant exception: schema error")
        == "Croissant Validation: Schema Incompatibility"
    )

    # 3. Exporter unsupported & Dataverse Export failures
    assert classify_harvest_error("Exporter not found on server") == "Exporter Not Supported on Server"
    assert classify_harvest_error("HTTP 403: Export Failed") == "Dataverse Server Export Failure"
    assert classify_harvest_error("Export Failed") == "Dataverse Server Export Failure"

    # 4. HTTP status codes
    assert classify_harvest_error("HTTP 401: Unauthorized") == "HTTP 401: Authentication Required (API Token)"
    assert (
        classify_harvest_error("HTTP 403: Forbidden (dataset restricted or requires authentication)")
        == "HTTP 403: Restricted Dataset (Authentication Required)"
    )
    assert classify_harvest_error("HTTP 403: Cloudflare Challenge") == "HTTP 403: Forbidden / Bot Protection (WAF)"
    assert classify_harvest_error("HTTP 403: Forbidden") == "HTTP 403: Forbidden"
    assert classify_harvest_error("HTTP 403") == "HTTP 403: Forbidden"
    assert classify_harvest_error("HTTP 404: Not Found") == "HTTP 404: Dataset / Exporter Not Found"
    assert classify_harvest_error("HTTP 410: Dataset Deaccessioned") == "HTTP 410: Dataset Deaccessioned"
    assert classify_harvest_error("HTTP 422: Unprocessable Entity") == "HTTP 422: Unprocessable Entity"
    assert classify_harvest_error("HTTP 500: Internal Server Error") == "HTTP 5xx: Server / Upstream Error"

    # 5. Network errors
    assert classify_harvest_error("Connection timed out (ReadTimeout)") == "Network: Request Timeout"
    assert (
        classify_harvest_error("Failed to establish a new connection: Connection refused")
        == "Network: Connection Failure"
    )
    assert classify_harvest_error("SSL: CERTIFICATE_VERIFY_FAILED") == "Network: SSL / TLS Certificate Error"
    assert (
        classify_harvest_error("certificate verify failed: unable to get local issuer certificate")
        == "Network: SSL Incomplete Chain (Missing Intermediate CA)"
    )
    assert (
        classify_harvest_error("certificate verify failed: certificate has expired")
        == "Network: SSL Certificate Expired"
    )
    assert (
        classify_harvest_error("Hostname mismatch: certificate is not valid for 'foo.example.com'")
        == "Network: SSL Hostname Mismatch"
    )
    assert (
        classify_harvest_error("certificate verify failed: self-signed certificate")
        == "Network: SSL Self-Signed Certificate"
    )

    # 6. Parse errors
    assert (
        classify_harvest_error("xml.etree.ElementTree.ParseError: syntax error") == "Parse Error: Malformed XML / JSON"
    )
    assert (
        classify_harvest_error("json.decoder.JSONDecodeError: Expecting value") == "Parse Error: Malformed XML / JSON"
    )

    # 7. Fallbacks
    assert classify_harvest_error("Some arbitrary error") == "Other Error"
    assert classify_harvest_error(None) == "Unknown Error"


def test_format_response_latency():
    import re

    from dartfx.dataverse.harvester import format_response_latency

    assert format_response_latency(None) == "-"
    fast_str = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", format_response_latency(1.2))
    assert "⚡" in fast_str
    assert "1.2s" in fast_str

    normal_str = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", format_response_latency(4.5))
    assert "🟢" in normal_str
    assert "4.5s" in normal_str

    mod_str = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", format_response_latency(9.0))
    assert "🟡" in mod_str
    assert "9.0s" in mod_str

    slow_str = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", format_response_latency(47.0))
    assert "🔴" in slow_str
    assert "47.0s" in slow_str

    err_str = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", format_response_latency(0.1, is_error=True))
    assert "❌" in err_str
    assert "0.1s" in err_str

    token_str = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", format_response_latency(0.5, requires_token=True))
    assert "🔒" in token_str
    assert "0.5s" in token_str


def test_analyze_harvest_errors_empty(tmp_path):
    from dartfx.dataverse.harvester import analyze_harvest_errors

    res = analyze_harvest_errors(tmp_path)
    assert res["total_errors"] == 0
    assert res["total_datasets"] == 0
    assert res["by_type"] == {}
    assert res["records"] == []


def test_analyze_harvest_errors_aggregation(tmp_path):
    import json

    from dartfx.dataverse.harvester import analyze_harvest_errors

    # Setup 2 server directories with .manifest.json files
    srv1_dir = tmp_path / "dataverse.nl"
    srv1_dir.mkdir()
    srv1_manifest = {
        "server": "dataverse.nl",
        "records": {},
        "errors": {
            "doi:10.34894/AAA::croissant": {
                "global_id": "doi:10.34894/AAA",
                "format": "croissant",
                "reason": "Croissant exception: FileObject(data.csv) ['md5', 'sha256'] missing",
                "failed_at": "2026-08-20T10:00:00Z",
                "non_recoverable": True,
            },
            "doi:10.34894/BBB::croissant": {
                "global_id": "doi:10.34894/BBB",
                "format": "croissant",
                "reason": "Croissant exception: FileObject(doc.pdf) ['md5', 'sha256'] missing",
                "failed_at": "2026-08-20T10:05:00Z",
                "non_recoverable": True,
            },
            "doi:10.34894/AAA::native": {
                "global_id": "doi:10.34894/AAA",
                "format": "native",
                "reason": "HTTP 404: Not found",
                "failed_at": "2026-08-20T10:10:00Z",
                "non_recoverable": True,
            },
        },
    }
    with open(srv1_dir / ".manifest.json", "w") as f:
        json.dump(srv1_manifest, f)

    srv2_dir = tmp_path / "dataverse.harvard.edu"
    srv2_dir.mkdir()
    srv2_manifest = {
        "server": "dataverse.harvard.edu",
        "records": {},
        "errors": {
            "doi:10.7910/DVN/123::ddi": {
                "global_id": "doi:10.7910/DVN/123",
                "format": "ddi",
                "reason": "HTTP 500: Internal Server Error",
                "failed_at": "2026-08-20T11:00:00Z",
                "non_recoverable": False,
            },
        },
    }
    with open(srv2_dir / ".manifest.json", "w") as f:
        json.dump(srv2_manifest, f)

    # Analyze all servers
    all_res = analyze_harvest_errors(tmp_path)
    assert all_res["total_errors"] == 4
    assert all_res["total_datasets"] == 3  # doi:.../AAA, BBB, 123
    assert all_res["servers_with_errors"] == 2
    assert all_res["by_type"]["Croissant Validation: Missing Checksum (md5/sha256)"] == 2
    assert all_res["by_type"]["HTTP 404: Dataset / Exporter Not Found"] == 1
    assert all_res["by_type"]["HTTP 5xx: Server / Upstream Error"] == 1
    assert all_res["by_format"]["croissant"] == 2
    assert all_res["by_format"]["native"] == 1
    assert all_res["by_format"]["ddi"] == 1
    assert all_res["by_server"]["dataverse.nl"] == 3
    assert all_res["by_server"]["dataverse.harvard.edu"] == 1

    # Filter by specific server
    nl_res = analyze_harvest_errors(tmp_path, server="dataverse.nl")
    assert nl_res["total_errors"] == 3
    assert nl_res["total_datasets"] == 2
    assert nl_res["servers_with_errors"] == 1


def test_cli_errors_command(tmp_path):
    import json

    from typer.testing import CliRunner

    from dartfx.dataverse.cli import app

    srv_dir = tmp_path / "dataverse.test"
    srv_dir.mkdir()
    manifest = {
        "server": "dataverse.test",
        "records": {},
        "errors": {
            "doi:10.1/A::croissant": {
                "global_id": "doi:10.1/A",
                "format": "croissant",
                "reason": "Croissant exception: missing md5",
                "failed_at": "2026-08-20T10:00:00Z",
                "non_recoverable": True,
            }
        },
    }
    with open(srv_dir / ".manifest.json", "w") as f:
        json.dump(manifest, f)

    runner = CliRunner()

    # Test Table Output
    res = runner.invoke(app, ["errors", str(tmp_path)])
    assert res.exit_code == 0
    assert "Harvest Error Analysis Summary" in res.stdout
    assert "Croissant Validation" in res.stdout

    # Test JSON Output
    res_json = runner.invoke(app, ["errors", str(tmp_path), "--format", "json"])
    assert res_json.exit_code == 0
    parsed = json.loads(res_json.stdout)
    assert parsed["total_errors"] == 1

    # Test CSV Output
    res_csv = runner.invoke(app, ["errors", str(tmp_path), "--format", "csv"])
    assert res_csv.exit_code == 0
    assert "error_type,count,percentage" in res_csv.stdout

    # Test breakdown flags
    res_fmt = runner.invoke(app, ["errors", str(tmp_path), "--by-format"])
    assert res_fmt.exit_code == 0

    res_srv = runner.invoke(app, ["errors", str(tmp_path), "--by-server"])
    assert res_srv.exit_code == 0

    res_det = runner.invoke(app, ["errors", str(tmp_path), "--details"])
    assert res_det.exit_code == 0
    assert "doi:10.1/A" in res_det.stdout


def test_sync_stats_datasets_tracking(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import dartfx.dataverse.harvester as h

    harvester = ServerHarvester("mock.server.org", tmp_path)

    # Mock fetch_active_datasets to return 2 active datasets
    monkeypatch.setattr(
        h,
        "fetch_active_datasets",
        MagicMock(
            return_value={
                "doi:10.1/dataset1": {"name": "Dataset 1", "updated_at": "2026-01-01T00:00:00Z"},
                "doi:10.1/dataset2": {"name": "Dataset 2", "updated_at": "2026-01-01T00:00:00Z"},
            }
        ),
    )
    # Mock fetch_metadata_record to return dummy bytes
    monkeypatch.setattr(
        h,
        "fetch_metadata_record",
        MagicMock(return_value=(b'{"data": 123}', ".json", None)),
    )

    stats = harvester.sync(
        metadata_formats="native",
        dry_run=True,
    )
    assert "datasets" in stats
    assert len(stats["datasets"]) == 2
    assert "doi:10.1/dataset1" in stats["datasets"]
    assert len(stats["added"]) == 2


def test_sync_limit_does_not_delete_existing_files(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import dartfx.dataverse.harvester as h

    harvester = ServerHarvester("mock.server.org", tmp_path)

    # Pre-populate manifest with 3 datasets
    harvester.manifest["records"] = {
        "doi:10.1/ds1::native": {"global_id": "doi:10.1/ds1", "path": "doi_10.1_ds1/metadata/native.json"},
        "doi:10.1/ds2::native": {"global_id": "doi:10.1/ds2", "path": "doi_10.1_ds2/metadata/native.json"},
        "doi:10.1/ds3::native": {"global_id": "doi:10.1/ds3", "path": "doi_10.1_ds3/metadata/native.json"},
    }
    # Create fake files on disk
    rel_paths = [
        "doi_10.1_ds1/metadata/native.json",
        "doi_10.1_ds2/metadata/native.json",
        "doi_10.1_ds3/metadata/native.json",
    ]
    for rel_p in rel_paths:
        p = harvester.server_dir / rel_p
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}")
    harvester._save_manifest()

    # Case 1: Sync with limit=1 returning only ds1. ds2 and ds3 must NOT be deleted!
    monkeypatch.setattr(
        h,
        "fetch_active_datasets",
        MagicMock(return_value={"doi:10.1/ds1": {"name": "DS 1", "updated_at": "2026-01-01T00:00:00Z"}}),
    )
    monkeypatch.setattr(
        h,
        "fetch_metadata_record",
        MagicMock(return_value=(b"{}", ".json", None)),
    )

    stats_limited = harvester.sync(metadata_formats="native", limit=1)
    assert len(stats_limited["deleted"]) == 0
    assert (harvester.server_dir / "doi_10.1_ds2/metadata/native.json").exists()
    assert (harvester.server_dir / "doi_10.1_ds3/metadata/native.json").exists()
    assert "doi:10.1/ds2::native" in harvester.manifest["records"]

    # Case 2: Full sync without limit (limit=0 / None) where ds2 and ds3 are genuinely gone from server
    stats_full = harvester.sync(metadata_formats="native", limit=0)
    assert len(stats_full["deleted"]) == 2
    assert not (harvester.server_dir / "doi_10.1_ds2/metadata/native.json").exists()
    assert not (harvester.server_dir / "doi_10.1_ds3/metadata/native.json").exists()
    assert "doi:10.1/ds2::native" not in harvester.manifest["records"]


def test_format_version():
    from dartfx.dataverse.harvester import format_version

    # Long commit hash / build metadata versions
    assert format_version("v1.3.1-bfb997c0ad8df94ef43fbd7d1af65be0020899") == "v1.3.1"
    assert format_version("1.3.1-bfb997c0ad8df94ef43fbd7d1af65be0020899") == "v1.3.1"
    assert format_version("v5.14-build123-abcdef") == "v5.14"
    assert format_version("6.0.1+build.456.git") == "v6.0.1"

    # Standard clean semver versions
    assert format_version("5.14") == "v5.14"
    assert format_version("v5.14") == "v5.14"
    assert format_version("6.2.1") == "v6.2.1"
    assert format_version("v6.2.1") == "v6.2.1"

    # Versions with spaces / build strings
    assert format_version("5.13 build 892-3498a") == "v5.13"

    # Single digit versions
    assert format_version("6") == "v6"
    assert format_version("v6") == "v6"

    # Empty / None / fallback cases
    assert format_version(None) == "-"
    assert format_version("") == "-"
    assert format_version("   ") == "-"
    assert format_version("-") == "-"


def test_non_existent_server_leaves_no_empty_directory(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import dartfx.dataverse.harvester as h

    # When ServerHarvester is instantiated, it should not create the directory yet
    server_host = "non-existent-server-12345.org"
    harvester = ServerHarvester(server_host, tmp_path)
    assert not (tmp_path / server_host).exists()

    # Mock fetch_active_datasets to return empty and fetch_server_stats to return not a dataverse server
    monkeypatch.setattr(h, "fetch_active_datasets", MagicMock(return_value={}))
    monkeypatch.setattr(
        h,
        "fetch_server_stats",
        MagicMock(return_value={"is_dataverse": False, "error": "DNS lookup failed"}),
    )

    stats = harvester.sync(metadata_formats="croissant")
    assert len(stats["errors"]) == 1
    reason = stats["errors"][0]["reason"]
    assert "Unreachable or not a valid Dataverse server" in reason or "DNS" in reason
    # Verify no empty directory was left behind in repo root
    assert not (tmp_path / server_host).exists()


def test_format_dataset_url():
    from dartfx.dataverse.harvester import format_dataset_url

    # Canonical DOI with server
    assert (
        format_dataset_url("doi:10.7910/DVN/WGCRY7", host="dataverse.harvard.edu")
        == "https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/WGCRY7"
    )

    # Canonical DOI without server (fallback to doi.org)
    assert format_dataset_url("doi:10.7910/DVN/WGCRY7") == "https://doi.org/10.7910/DVN/WGCRY7"

    # Handle with server
    assert (
        format_dataset_url("hdl:1902.1/21929", host="dataverse.harvard.edu")
        == "https://dataverse.harvard.edu/dataset.xhtml?persistentId=hdl:1902.1/21929"
    )

    # Handle without server (fallback to hdl.handle.net)
    assert format_dataset_url("hdl:1902.1/21929") == "https://hdl.handle.net/1902.1/21929"

    # Sanitized directory format
    assert (
        format_dataset_url("doi_10.5683_SP3_7ZG4XV", host="borealisdata.ca")
        == "https://borealisdata.ca/dataset.xhtml?persistentId=doi:10.5683/SP3/7ZG4XV"
    )

    # Direct URL
    assert (
        format_dataset_url("https://dataverse.harvard.edu/dataset.xhtml?id=123")
        == "https://dataverse.harvard.edu/dataset.xhtml?id=123"
    )

    # All datasets placeholder
    assert (
        format_dataset_url("dataverse.unc.edu (all datasets)", host="dataverse.unc.edu") == "https://dataverse.unc.edu"
    )

    # Empty / None
    assert format_dataset_url(None) is None
    assert format_dataset_url("-") is None
    assert format_dataset_url("Unknown") is None


def test_render_harvest_errors_links():
    import io

    from rich.console import Console

    from dartfx.dataverse.harvester import render_harvest_errors

    analysis = {
        "total_errors": 1,
        "total_datasets": 1,
        "servers_with_errors": 1,
        "by_type": {"HTTP 404: Dataset / Exporter Not Found": 1},
        "by_format": {"croissant": 1},
        "by_server": {"dataverse.nl": 1},
        "records": [
            {
                "server": "dataverse.nl",
                "pid": "doi:10.34894/GJKOCJ",
                "url": "https://dataverse.nl/dataset.xhtml?persistentId=doi:10.34894/GJKOCJ",
                "format": "croissant",
                "error_type": "HTTP 404: Dataset / Exporter Not Found",
                "reason": "HTTP 404 Not Found",
                "failed_at": "2026-10-05T00:00:00Z",
                "non_recoverable": True,
            }
        ],
    }

    buf = io.StringIO()
    test_console = Console(file=buf, width=200, force_terminal=True, color_system=None)
    render_harvest_errors(analysis, details=True, console_out=test_console)
    output = buf.getvalue()

    assert "Detailed Error Records" in output
    assert "doi:10.34894/GJKOCJ" in output
    assert "dataverse.nl" in output


def test_fetch_metadata_record_oai_ddi(monkeypatch):
    import requests

    from dartfx.dataverse.harvester import fetch_metadata_record

    class MockResponse:
        status_code = 200
        content = b"<codeBook>Mock OAI-DDI XML</codeBook>"

    def mock_get(url, *_args, **_kwargs):
        assert "exporter=oai_ddi" in url
        return MockResponse()

    monkeypatch.setattr(requests, "get", mock_get)

    content, ext, err = fetch_metadata_record("demo.dataverse.org", "doi:10.5072/FK2/TEST", metadata_format="oai_ddi")
    assert content == b"<codeBook>Mock OAI-DDI XML</codeBook>"
    assert ext == ".oai-ddi.xml"
    assert err is None


def test_fetch_metadata_record_croissant_slim(monkeypatch):
    import requests

    from dartfx.dataverse.harvester import fetch_metadata_record

    class MockResponse:
        status_code = 200
        content = b'{"@context": "http://schema.org", "@type": "Dataset", "name": "Slim Test"}'

    def mock_get(url, *_args, **_kwargs):
        assert "exporter=croissantSlim" in url
        return MockResponse()

    monkeypatch.setattr(requests, "get", mock_get)

    content, ext, err = fetch_metadata_record(
        "demo.dataverse.org", "doi:10.5072/FK2/SLIM", metadata_format="croissant_slim"
    )
    assert content == b'{"@context": "http://schema.org", "@type": "Dataset", "name": "Slim Test"}'
    assert ext == ".croissant-slim.json"
    assert err is None


def test_fetch_metadata_record_oai_ore(monkeypatch):
    import requests

    from dartfx.dataverse.harvester import fetch_metadata_record

    class MockResponse:
        status_code = 200
        content = b'{"@id": "https://doi.org/10.5072/FK2/ORE", "describes": {}}'

    def mock_get(url, *_args, **_kwargs):
        assert "exporter=OAI_ORE" in url
        return MockResponse()

    monkeypatch.setattr(requests, "get", mock_get)

    content, ext, err = fetch_metadata_record("demo.dataverse.org", "doi:10.5072/FK2/ORE", metadata_format="oai_ore")
    assert content == b'{"@id": "https://doi.org/10.5072/FK2/ORE", "describes": {}}'
    assert ext == ".ore.json"
    assert err is None


def test_fetch_metadata_record_dcterms(monkeypatch):
    import requests

    from dartfx.dataverse.harvester import fetch_metadata_record

    class MockResponse:
        status_code = 200
        content = b'<dcterms:record xmlns:dcterms="http://purl.org/dc/terms/"><dcterms:title>DC</dcterms:title></dcterms:record>'

    def mock_get(url, *_args, **_kwargs):
        assert "exporter=dcterms" in url
        return MockResponse()

    monkeypatch.setattr(requests, "get", mock_get)

    content, ext, err = fetch_metadata_record("demo.dataverse.org", "doi:10.5072/FK2/DC", metadata_format="dcterms")
    assert content is not None
    assert b"dcterms:record" in content
    assert ext == ".dcterms.xml"
    assert err is None


def test_fetch_server_export_formats_and_support_filtering(monkeypatch):
    import requests

    from dartfx.dataverse.harvester import fetch_server_export_formats, is_format_supported_on_server

    class MockResponse:
        status_code = 200

        def json(self):
            return {
                "status": "OK",
                "data": {
                    "OAI_ORE": {},
                    "Datacite": {},
                    "oai_dc": {},
                    "schema.org": {},
                    "ddi": {},
                    "dcterms": {},
                    "dataverse_json": {},
                    "oai_ddi": {},
                },
            }

    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: MockResponse())

    exporters = fetch_server_export_formats("borealisdata.ca")
    assert exporters is not None
    assert "ddi" in exporters
    assert "croissantslim" not in exporters

    # Test format support checking
    assert is_format_supported_on_server("native", exporters) is True
    assert is_format_supported_on_server("ddi", exporters) is True
    assert is_format_supported_on_server("oai_ddi", exporters) is True
    assert is_format_supported_on_server("schema.org", exporters) is True
    assert is_format_supported_on_server("datacite", exporters) is True
    assert is_format_supported_on_server("oai_ore", exporters) is True
    assert is_format_supported_on_server("dcterms", exporters) is True
    assert is_format_supported_on_server("croissant_slim", exporters) is False

    # When exporters is None (endpoint unavailable), assume True as fallback
    assert is_format_supported_on_server("croissant_slim", None) is True


def test_get_ca_bundle_for_host(tmp_path: Path) -> None:
    from dartfx.dataverse.harvester import get_ca_bundle_for_host

    # When file does not exist
    assert get_ca_bundle_for_host("test.dataverse.org", cache_dir=tmp_path) is None

    # When file exists and non-empty
    bundle_file = tmp_path / "test.dataverse.org.pem"
    bundle_file.write_text("-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----", encoding="utf-8")
    assert get_ca_bundle_for_host("test.dataverse.org", cache_dir=tmp_path) == str(bundle_file)


def test_classify_server_availability() -> None:
    from dartfx.dataverse.harvester import classify_server_availability

    assert classify_server_availability("Online", is_dataverse=True) == "accessible"
    assert classify_server_availability("Online (Cached)", is_dataverse=True) == "accessible"
    assert classify_server_availability("Online (AIA Fixed)", is_dataverse=True) == "accessible"
    assert classify_server_availability("HTTP (SSL Failed)", is_dataverse=True) == "accessible"
    assert classify_server_availability("Auth Required", is_dataverse=True, requires_token=True) == "restricted"
    assert classify_server_availability("Forbidden (403)", is_dataverse=True) == "restricted"
    assert classify_server_availability("Not a Dataverse server", is_dataverse=False) == "offline"
    assert classify_server_availability("Connection Failure", is_dataverse=False, error="timeout") == "offline"


def test_resolve_aia_intermediate_ca(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import MagicMock

    from dartfx.dataverse.harvester import resolve_aia_intermediate_ca

    mock_der = b"some_der_bytes\x00http://pki.example.org/intermediate.crt\x00more_bytes"

    mock_sock = MagicMock()
    mock_ssock = MagicMock()
    mock_ssock.getpeercert.return_value = mock_der
    mock_sock.__enter__.return_value = mock_sock
    mock_ssock.__enter__.return_value = mock_ssock

    monkeypatch.setattr("socket.create_connection", lambda *_args, **_kwargs: mock_sock)
    mock_ctx = MagicMock()
    mock_ctx.wrap_socket.return_value = mock_ssock
    monkeypatch.setattr("ssl.create_default_context", lambda: mock_ctx)

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b"-----BEGIN CERTIFICATE-----\nMOCK_INTERMEDIATE\n-----END CERTIFICATE-----"
    monkeypatch.setattr("requests.get", lambda _url, **_kwargs: mock_resp)

    bundle_path = resolve_aia_intermediate_ca("test.dataverse.org", cache_dir=tmp_path)
    assert bundle_path is not None
    assert bundle_path.exists()
    content = bundle_path.read_text(encoding="utf-8")
    assert "MOCK_INTERMEDIATE" in content


def test_display_server_stats_shows_aia_fixed(monkeypatch) -> None:
    from dartfx.dataverse.harvester import display_server_stats

    inst = {
        "hostname": "dataverse.example.org",
        "name": "Test AIA Dataverse Server",
        "country": "United States",
        "country_code": "US",
    }

    stat = {
        "is_dataverse": True,
        "datasets": 120,
        "files": 450,
        "tabular_files": 200,
        "version": "6.0",
        "latency_seconds": 1.2,
        "aia_repaired": True,
        "error": None,
    }

    monkeypatch.setattr("dartfx.dataverse.harvester.get_global_installations", lambda **_kwargs: [inst])
    monkeypatch.setattr("dartfx.dataverse.harvester.fetch_server_stats", lambda *_args, **_kwargs: stat)

    records = display_server_stats(server="dataverse.example.org", format="json")
    assert len(records) == 1
    assert records[0]["status"] == "Online (AIA Fixed)"
    assert records[0]["aia_repaired"] is True
    assert records[0]["availability"] == "accessible"


def test_display_server_stats_json_and_markdown(monkeypatch, capsys, tmp_path: Path) -> None:
    from dartfx.dataverse.harvester import display_server_stats

    inst1 = {"hostname": "dataverse.nl", "name": "DataverseNL", "country": "Netherlands", "country_code": "NL"}
    inst2 = {
        "hostname": "dataverse.harvard.edu",
        "name": "Harvard Dataverse",
        "country": "United States",
        "country_code": "US",
    }

    mock_stats = {
        "dataverse.nl": {
            "is_dataverse": True,
            "datasets": 15000,
            "files": 60000,
            "tabular_files": 12000,
            "latency_seconds": 1.1,
            "version": "6.1",
        },
        "dataverse.harvard.edu": {
            "is_dataverse": True,
            "datasets": 150000,
            "files": 800000,
            "tabular_files": 200000,
            "latency_seconds": 2.2,
            "version": "6.2",
        },
    }

    monkeypatch.setattr("dartfx.dataverse.harvester.get_global_installations", lambda **_kwargs: [inst1, inst2])
    monkeypatch.setattr(
        "dartfx.dataverse.harvester.fetch_server_stats",
        lambda host, **_kwargs: mock_stats.get(host, {"is_dataverse": False, "error": "Unknown"}),
    )

    # 1. Test JSON output
    records = display_server_stats(format="json", sort_by="datasets", descending=True)
    captured = capsys.readouterr()
    assert len(records) == 2
    assert records[0]["hostname"] == "dataverse.harvard.edu"
    assert records[1]["hostname"] == "dataverse.nl"
    parsed_json = json.loads(captured.out)
    assert len(parsed_json) == 2
    assert parsed_json[0]["datasets"] == 150000

    # 2. Test Markdown output
    records_md = display_server_stats(format="markdown")
    captured_md = capsys.readouterr()
    assert len(records_md) == 2
    assert "| Hostname | Country | Version | Datasets | Files | Tabular | Tab % | Latency | Status |" in captured_md.out
    assert "|:---|:---:|:---:|---:|---:|---:|---:|:---:|:---|" in captured_md.out
    assert "[dataverse.nl](https://dataverse.nl)" in captured_md.out
    assert "150,000" in captured_md.out
    assert "165,000 total datasets indexed" in captured_md.out

    # 3. Test File output
    out_file = tmp_path / "stats.md"
    display_server_stats(format="markdown", output=out_file)
    assert out_file.exists()
    assert "165,000 total datasets indexed" in out_file.read_text(encoding="utf-8")


def test_smart_request_adaptive_failover(monkeypatch):
    from dartfx.dataverse.harvester import (
        _HOST_USER_AGENT_PREFERENCE,
        DEFAULT_API_USER_AGENT,
        DEFAULT_BROWSER_USER_AGENT,
        smart_request,
    )

    test_host = "adaptive-test.org"
    _HOST_USER_AGENT_PREFERENCE.pop(test_host, None)

    class MockResponse:
        def __init__(self, status_code: int, text: str, headers: dict | None = None):
            self.status_code = status_code
            self.text = text
            self.headers = headers or {}

    calls = []

    def mock_request(_method, _url, headers=None, **_kwargs):
        ua = headers.get("User-Agent") if headers else None
        calls.append(ua)
        if ua == DEFAULT_API_USER_AGENT:
            # Simulates an anti-bot challenge on API UA
            return MockResponse(
                403,
                "<html><body>Just a moment... Cloudflare challenge</body></html>",
                {"Set-Cookie": "__cf_bm=123"},
            )
        else:
            # Browser UA passes through
            return MockResponse(200, '{"status": "OK", "data": {}}')

    monkeypatch.setattr("requests.request", mock_request)
    monkeypatch.setattr("requests.get", lambda url, headers=None, **kw: mock_request("get", url, headers=headers, **kw))

    resp = smart_request("get", f"https://{test_host}/api/info/version")
    assert resp.status_code == 200
    assert len(calls) == 2
    assert calls[0] == DEFAULT_API_USER_AGENT
    assert calls[1] == DEFAULT_BROWSER_USER_AGENT
    # Preference cached
    assert _HOST_USER_AGENT_PREFERENCE[test_host] == DEFAULT_BROWSER_USER_AGENT

    # Subsequent request uses cached preference directly
    calls.clear()
    resp2 = smart_request("get", f"https://{test_host}/api/info/version")
    assert resp2.status_code == 200
    assert len(calls) == 1
    assert calls[0] == DEFAULT_BROWSER_USER_AGENT
