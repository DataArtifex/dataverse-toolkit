from typing import Any
from unittest.mock import MagicMock

import pytest

from dartfx.dataverse.dataverse import DataverseServer, SearchParameters


def _mock_search_request(monkeypatch: pytest.MonkeyPatch, server: DataverseServer) -> MagicMock:
    counts = {"dataverse": 12, "dataset": 30, "file": 70}

    def _fake_request(_method: str, _url: str, **kwargs: Any) -> MagicMock:
        params = kwargs.get("params") or {}
        type_param = params.get("type")
        if isinstance(type_param, list):
            total = sum(counts.get(t, 0) for t in type_param)
        elif isinstance(type_param, str):
            total = counts.get(type_param, 0)
        else:
            total = sum(counts.values())

        resp = MagicMock()
        resp.status_code = 200
        resp.text = ""
        resp.headers = {"Content-Type": "application/json"}
        resp.json.return_value = {
            "status": "OK",
            "data": {"total_count": total, "items": [{"type": type_param or "dataset"}]},
        }
        return resp

    mock_request = MagicMock(side_effect=_fake_request)
    monkeypatch.setattr(server.session, "request", mock_request)
    return mock_request


def test_harvard_demo_all(test_server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_request = _mock_search_request(monkeypatch, test_server)
    params = SearchParameters()
    data = test_server.search(params)
    mock_request.assert_called_once()
    assert data["status"] == "OK"
    assert data["data"]["total_count"] == 112


def test_search_all_dataverses(test_server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_request = _mock_search_request(monkeypatch, test_server)
    params = SearchParameters(type=["dataverse"], per_page=1)
    data = test_server.search(params)
    mock_request.assert_called_once()
    assert mock_request.call_args.kwargs["params"]["type"] == ["dataverse"]
    assert mock_request.call_args.kwargs["params"]["per_page"] == 1
    assert data["data"]["total_count"] == 12


def test_search_all_datasets(test_server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_request = _mock_search_request(monkeypatch, test_server)
    params = SearchParameters(type=["dataset"], per_page=1)
    data = test_server.search(params)
    mock_request.assert_called_once()
    assert mock_request.call_args.kwargs["params"]["type"] == ["dataset"]
    assert data["data"]["total_count"] == 30


def test_search_all_files(test_server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_request = _mock_search_request(monkeypatch, test_server)
    params = SearchParameters(type=["file"], per_page=1)
    data = test_server.search(params)
    mock_request.assert_called_once()
    assert mock_request.call_args.kwargs["params"]["type"] == ["file"]
    assert data["data"]["total_count"] == 70


def test_search_all_files_and_datasets(test_server: DataverseServer, monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_search_request(monkeypatch, test_server)
    params = SearchParameters(type="dataset", per_page=1)
    data = test_server.search(params)
    total_datasets = data["data"]["total_count"]
    params.type = "file"
    data = test_server.search(params)
    total_files = data["data"]["total_count"]
    params.type = ["dataset", "file"]
    data = test_server.search(params)
    total_both = data["data"]["total_count"]
    assert total_datasets + total_files == total_both
    assert data["status"] == "OK"


def test_cli_search_command(monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from typer.testing import CliRunner

    from dartfx.dataverse.cli import app

    mock_results = {
        "status": "OK",
        "data": {
            "total_count": 1,
            "items": [
                {
                    "type": "dataset",
                    "name": "Test Study on Climate",
                    "global_id": "doi:10.5072/FK2/TEST123",
                    "url": "https://doi.org/10.5072/FK2/TEST123",
                    "published_at": "2026-01-01T00:00:00Z",
                }
            ],
        },
    }

    class MockServer:
        def search(self, _params: Any) -> dict[str, Any]:
            return mock_results

    monkeypatch.setattr("dartfx.dataverse.cli.get_server", lambda *_args, **_kwargs: MockServer())

    runner = CliRunner()
    result_table = runner.invoke(app, ["search", "climate", "--limit", "1"])
    assert result_table.exit_code == 0
    assert "Test Study" in result_table.stdout
    assert "dataset" in result_table.stdout

    result_csv = runner.invoke(app, ["search", "climate", "--format", "csv"])
    assert result_csv.exit_code == 0
    assert "url" in result_csv.stdout
    assert "https://doi.org/10.5072/FK2/TEST123" in result_csv.stdout

    result_json = runner.invoke(app, ["search", "climate", "--format", "json"])
    assert result_json.exit_code == 0
    data = json.loads(result_json.stdout)
    assert data["data"]["total_count"] == 1
