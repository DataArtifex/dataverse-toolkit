from unittest.mock import MagicMock

import pytest

from dartfx.dataverse import DataverseServer, ServerInstallation


def test_get_info_export_formats(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test fetching export formats without relying on a live Dataverse server."""
    installation = ServerInstallation(hostname="dataverse.example.org")
    server = DataverseServer(server=installation)

    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.text = ""
    fake_response.headers = {"Content-Type": "application/json"}
    fake_response.json.return_value = {
        "status": "OK",
        "data": {
            "ddi": {"displayName": "DDI", "isHarvestable": True},
            "Datacite": {"displayName": "DataCite", "isHarvestable": True},
            "dataverse_json": {"displayName": "Dataverse JSON", "isHarvestable": True},
        },
    }

    mock_request = MagicMock(return_value=fake_response)
    monkeypatch.setattr(server.session, "request", mock_request)

    results = server.get_info_export_formats()

    mock_request.assert_called_once()
    method, url = mock_request.call_args.args[:2]
    assert method.upper() == "GET"
    assert url.endswith("/api/info/exportFormats")

    assert results is not None
    assert results.get("status") == "OK"
    assert "data" in results
    assert isinstance(results["data"], dict)

    formats = results["data"]
    assert "ddi" in formats
    assert "Datacite" in formats
    assert "dataverse_json" in formats
