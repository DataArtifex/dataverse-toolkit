"""Unit tests for DataverseServer.check_health() and is_healthy()."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from dartfx.dataverse.dataverse import DataverseServer


def _mock_response(status_code: int = 200, json_data: dict | None = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.url = "https://dv.example.org/api/info/version"
    if json_data is not None:
        resp.json.return_value = json_data
    else:
        resp.json.side_effect = ValueError("No JSON")
    return resp


def test_dataverse_check_health_status() -> None:
    server = DataverseServer("dv.example.org", api_key="secret-token")
    v_resp = _mock_response(200, {"status": "OK", "data": {"version": "6.5", "build": "abc123"}})
    s_resp = _mock_response(200, {"status": "OK", "data": {"total_count": 420}})
    si_resp = _mock_response(200, {"status": "OK", "data": {"message": "Example DV"}})
    ef_resp = _mock_response(200, {"status": "OK", "data": [{"name": "ddi"}]})

    with patch("dartfx.dataverse.dataverse.requests.get", side_effect=[v_resp, s_resp, si_resp, ef_resp]) as mock_get:
        report = server.check_health(level="status")

    assert report.platform == "dataverse"
    assert report.status == "pass"
    assert report.healthy is True
    assert report.software_version == "6.5"
    assert report.dataset_count == 420
    assert report.extended["build"] == "abc123"
    assert report.extended["server_name"] == "Example DV"
    assert mock_get.call_args_list[0].kwargs["headers"]["X-Dataverse-key"] == "secret-token"


def test_dataverse_check_health_waf_blocked() -> None:
    server = DataverseServer("waf.example.org")
    waf_resp = _mock_response(403, text="<html>Cloudflare security check - not a bot</html>")

    with patch("dartfx.dataverse.dataverse.requests.get", return_value=waf_resp):
        report = server.check_health(level="health")

    assert report.status == "fail"
    assert report.healthy is False
    assert report.availability == "restricted"
    assert report.error_category == "waf_blocked"
    assert report.blocking_provider == "cloudflare"
    assert report.extended["waf_detected"] is True


def test_dataverse_check_health_search_requires_auth() -> None:
    server = DataverseServer("priv.example.org")
    v_resp = _mock_response(200, {"status": "OK", "data": {"version": "6.2"}})
    s_resp = _mock_response(401, text="Unauthorized")

    with patch("dartfx.dataverse.dataverse.requests.get", side_effect=[v_resp, s_resp]):
        report = server.check_health(level="health")

    assert report.status == "warn"
    assert report.healthy is True
    assert report.requires_auth is True
    assert report.software_version == "6.2"
