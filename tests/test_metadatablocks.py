from unittest.mock import MagicMock

import pytest

from dartfx.dataverse.dataverse import DataverseServer


def _make_json_response(payload: dict[str, object]) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.text = ""
    resp.headers = {"Content-Type": "application/json"}
    resp.json.return_value = payload
    return resp


def test_all_blocks(test_server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_request = MagicMock(
        return_value=_make_json_response(
            {"status": "OK", "data": [{"id": 1, "name": "citation", "displayName": "Citation Metadata"}]}
        )
    )
    monkeypatch.setattr(test_server.session, "request", mock_request)

    data = test_server.get_metadatablocks()

    mock_request.assert_called_once()
    method, url = mock_request.call_args.args[:2]
    assert method.upper() == "GET"
    assert url.endswith("/api/metadatablocks")
    assert data["status"] == "OK"
    assert len(data["data"]) == 1


def test_citation_block(test_server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_request = MagicMock(
        return_value=_make_json_response(
            {"status": "OK", "data": {"id": 1, "name": "citation", "fields": {"title": {}}}}
        )
    )
    monkeypatch.setattr(test_server.session, "request", mock_request)

    data = test_server.get_metadatablock("citation")

    mock_request.assert_called_once()
    method, url = mock_request.call_args.args[:2]
    assert method.upper() == "GET"
    assert url.endswith("/api/metadatablocks/citation")
    assert data["status"] == "OK"
    assert data["data"]["name"] == "citation"
