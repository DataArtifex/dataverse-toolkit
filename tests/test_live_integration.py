"""Opt-in live integration tests against public Dataverse installations.

Excluded from default ``pytest`` runs (both local and push/PR CI) via
``addopts = [..., "-m", "not live"]``. Run explicitly with::

    pytest -m live -rs

Transient network failures, WAF/cloud-IP blocks (403), rate limits (429), and
upstream 5xx outages skip gracefully rather than failing the test run, while
contract/parsing errors (400, 404, malformed JSON/XML) still fail loudly.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
import requests

from dartfx.dataverse import DataverseServer, ServerInstallation
from dartfx.dataverse.dataverse import DataverseApiError, SearchParameters

pytestmark = pytest.mark.live

_TRANSIENT_HTTP_STATUSES = {403, 429, 502, 503, 504}


@contextmanager
def _live_api_guard(host: str) -> Iterator[None]:
    """Skip cleanly on unreachable hosts, WAF blocks (403), or transient 5xx/429 responses."""
    try:
        yield
    except requests.RequestException as exc:
        pytest.skip(f"Live server {host} unreachable: {exc}")
    except DataverseApiError as exc:
        if exc.status_code in _TRANSIENT_HTTP_STATUSES:
            pytest.skip(f"Live server {host} returned transient/WAF status {exc.status_code}: {exc}")
        raise


def test_live_info_server_and_version() -> None:
    server = DataverseServer("demo.dataverse.org", lookup_installation=False)
    with _live_api_guard("demo.dataverse.org"):
        server_info = server.get_info_server()
        version_info = server.get_info_version()
    assert server_info.get("status") == "OK"
    assert version_info.get("status") == "OK"


def test_live_info_export_formats() -> None:
    server = DataverseServer(ServerInstallation(hostname="dataverse.harvard.edu"))
    with _live_api_guard("dataverse.harvard.edu"):
        results = server.get_info_export_formats()
    assert results is not None
    assert results.get("status") == "OK"
    assert isinstance(results.get("data"), dict)


def test_live_get_dataset_and_exports() -> None:
    server = DataverseServer(ServerInstallation(name="Borealis", hostname="borealisdata.ca"))
    with _live_api_guard("borealisdata.ca"):
        ds = server.get_dataset("doi:10.5683/SP3/N5BRUY")
        oai_dc = server.get_dataset_export("doi:10.5683/SP3/FNS9EF", "oai_dc")
        ddi = server.get_dataset_export("doi:10.5683/SP3/FNS9EF", "ddi")
    assert ds["status"] == "OK"
    assert ds["data"]["protocol"] == "doi"
    assert isinstance(oai_dc, str)
    assert "<oai_dc:dc" in oai_dc or "Dublin Core" in oai_dc
    assert isinstance(ddi, str)
    assert "codeBook" in ddi or "DDI" in ddi


def test_live_metadatablocks() -> None:
    server = DataverseServer("demo.dataverse.org", lookup_installation=False)
    with _live_api_guard("demo.dataverse.org"):
        blocks = server.get_metadatablocks()
        citation = server.get_metadatablock("citation")
    assert blocks.get("status") == "OK"
    assert citation.get("status") == "OK"


def test_live_search() -> None:
    server = DataverseServer("demo.dataverse.org", lookup_installation=False)
    with _live_api_guard("demo.dataverse.org"):
        data = server.search(SearchParameters(type=["dataset"], per_page=1))
    assert data.get("status") == "OK"
    assert "total_count" in data["data"]
