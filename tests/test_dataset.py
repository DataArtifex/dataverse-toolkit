from unittest.mock import MagicMock

import pytest

from dartfx.dataverse import DataverseServer, ServerInstallation


def _make_response(status_code: int = 200, *, json_data: object = None, text: str = "") -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = text
    resp.headers = {"Content-Type": "application/xml" if text else "application/json"}
    if json_data is not None:
        resp.json.return_value = json_data
    return resp


@pytest.fixture
def server() -> DataverseServer:
    """Fixture for mocked Borealis Dataverse tests."""
    installation = ServerInstallation(name="Borealis", hostname="borealisdata.ca")
    return DataverseServer(installation)


def test_get_dataset(server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test retrieving dataset metadata by persistent identifier."""
    identifier = "doi:10.5683/SP3/N5BRUY"
    mock_request = MagicMock(
        return_value=_make_response(
            json_data={
                "status": "OK",
                "data": {
                    "protocol": "doi",
                    "authority": "10.5683",
                    "identifier": "SP3/N5BRUY",
                },
            }
        )
    )
    monkeypatch.setattr(server.session, "request", mock_request)

    result = server.get_dataset(identifier)

    mock_request.assert_called_once()
    method, url = mock_request.call_args.args[:2]
    assert method.upper() == "GET"
    assert "/api/datasets/:persistentId/" in url
    assert result["status"] == "OK"
    assert "data" in result
    assert result["data"]["protocol"] == "doi"
    assert result["data"]["authority"] == "10.5683"


def test_get_dataset_export(server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test retrieving a dataset in Dublin Core (oai_dc) export format."""
    identifier = "doi:10.5683/SP3/FNS9EF"
    xml_payload = (
        '<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/">'
        "<dc:title>Sample Dataset</dc:title></oai_dc:dc>"
    )
    mock_request = MagicMock(return_value=_make_response(text=xml_payload))
    monkeypatch.setattr(server.session, "request", mock_request)

    result = server.get_dataset_export(identifier, "oai_dc")

    mock_request.assert_called_once()
    method, url = mock_request.call_args.args[:2]
    assert method.upper() == "GET"
    assert "/api/datasets/export" in url
    assert isinstance(result, str)
    assert "<oai_dc:dc" in result or "Dublin Core" in result


def test_get_dataset_export_ddi(server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    """Test retrieving a dataset in DDI export format."""
    identifier = "doi:10.5683/SP3/FNS9EF"
    xml_payload = '<codeBook xmlns="ddi:codebook:2_5"><docDscr/></codeBook>'
    mock_request = MagicMock(return_value=_make_response(text=xml_payload))
    monkeypatch.setattr(server.session, "request", mock_request)

    result = server.get_dataset_export(identifier, "ddi")

    mock_request.assert_called_once()
    method, url = mock_request.call_args.args[:2]
    assert method.upper() == "GET"
    assert "/api/datasets/export" in url
    assert isinstance(result, str)
    assert "codeBook" in result or "DDI" in result
