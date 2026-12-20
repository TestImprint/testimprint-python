"""Exercise the CLI on loopback and simulate the Cloud transport."""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch

import pytest

from testimprint_pytest import upload
from testimprint_pytest.report import ReportError


@pytest.fixture
def artifact(tmp_path, monkeypatch):
    path = tmp_path / "results.json"
    path.write_text(
        json.dumps(
            {
                "framework": "custom",
                "reportId": "pytest:build-7",
                "results": [
                    {"testId": "pytest:" + "b" * 64, "title": "test_ok", "status": "passed"}
                ],
            }
        )
    )
    monkeypatch.setenv("TESTIMPRINT_API_KEY", "synthetic-cloud-key")
    monkeypatch.setenv("TESTIMPRINT_LOCAL_API_KEY", "synthetic-local-key")
    monkeypatch.delenv("TESTIMPRINT_API_URL", raising=False)
    return path


def test_real_loopback_cli_same_file_twice(artifact, monkeypatch, capsys):
    uploads = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            uploads.append((self.path, self.headers["Authorization"], body))
            self.send_response(201)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {"reportId": "pytest:build-7", "duplicate": len(uploads) > 1, "imported": 1}
                ).encode()
            )

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            monkeypatch.setattr(
                sys,
                "argv",
                [
                    "testimprint-pytest",
                    "upload",
                    str(artifact),
                    "--local-port",
                    str(server.server_port),
                ],
            )
            assert upload.main() == 0
            assert upload.main() == 0
        finally:
            server.shutdown()
            thread.join(timeout=3)
    assert uploads == [("/api/import", "Bearer synthetic-local-key", artifact.read_bytes())] * 2
    assert capsys.readouterr().out.splitlines() == ["Imported 1 test.", "Already imported 1 test."]


@pytest.mark.parametrize("status", [301, 307, 401, 403, 409, 413, 500])
def test_fixed_destination_no_redirect_or_credential_logs(status, artifact, monkeypatch, capsys):
    with patch.object(upload.http.client, "HTTPSConnection") as https:
        response = https.return_value.getresponse.return_value
        response.status = status
        response.read.return_value = b"private response"
        monkeypatch.setattr(
            sys, "argv", ["testimprint-pytest", "upload", str(artifact), "--cloud"]
        )
        assert upload.main() == 1
        https.assert_called_once_with("app.testimprint.com", timeout=30)
        https.return_value.request.assert_called_once_with(
            "POST",
            "/api/import",
            body=artifact.read_bytes(),
            headers={
                "Authorization": "Bearer synthetic-cloud-key",
                "Content-Type": "application/json",
            },
        )
        response.read.assert_not_called()
        https.return_value.close.assert_called_once()
        errors = capsys.readouterr().err
        assert f"HTTP {status}" in errors
        assert "private" not in errors and "synthetic-" not in errors


@pytest.mark.parametrize(
    "receipt", [b"ok", b"{}", b'{"imported":1,"duplicate":false,"reportId":"another"}']
)
def test_ambiguous_receipt_fails_closed(artifact, receipt):
    with patch.object(upload.http.client, "HTTPSConnection") as https:
        response = https.return_value.getresponse.return_value
        response.status = 201
        response.read.return_value = receipt
        with pytest.raises(ReportError, match="Unconfirmed"):
            upload.upload(artifact, None)


def test_credentials_are_separate(artifact, monkeypatch):
    monkeypatch.setenv("TESTIMPRINT_API_URL", "https://invalid.test")
    monkeypatch.delenv("TESTIMPRINT_LOCAL_API_KEY")
    with pytest.raises(ReportError, match="conflicts"):
        upload.upload(artifact, None)
    with pytest.raises(ReportError, match="LOCAL_API_KEY"):
        upload.upload(artifact, 3001)
    monkeypatch.setenv("TESTIMPRINT_LOCAL_API_KEY", "test_ok")
    with pytest.raises(ReportError, match="contains the configured credential"):
        upload.upload(artifact, 3001)


def test_invalid_artifact(artifact, monkeypatch):
    data = json.loads(artifact.read_bytes())
    data["results"] *= 2
    artifact.write_text(json.dumps(data))
    with pytest.raises(ReportError, match="unique"):
        upload.read_report(artifact)
    monkeypatch.setattr(upload, "MAX_BYTES", 8)
    with pytest.raises(ReportError, match="exceeds"):
        upload.read_report(artifact)


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "invalid"},
        {"title": "test_case[actual parameter]"},
        {"duration": True},
        {"dataset": "sensitive"},
        {"errorMessage": "sensitive traceback"},
        {"properties": [{"name": "extra", "value": "sensitive output"}]},
        {"properties": [{"name": "pytest.worker", "value": "sensitive"}]},
        {"properties": [{"name": "pytest.outcome", "value": "passed", "trace": "sensitive"}]},
        {"retries": 1, "attempts": [{"status": "failed", "duration": 10}]},
        {
            "retries": 1,
            "duration": 10,
            "attempts": [
                {"status": "failed", "duration": 1, "message": "sensitive"},
                {"status": "passed", "duration": 10},
            ],
        },
        {
            "retries": 1,
            "duration": 10,
            "attempts": [
                {"status": "failed", "duration": 1},
                {"status": "failed", "duration": 10},
            ],
        },
    ],
)
def test_rejects_unexpected_result_data_before_connecting(artifact, fields):
    data = json.loads(artifact.read_bytes())
    data["results"][0].update(fields)
    artifact.write_text(json.dumps(data))
    with patch.object(upload.http.client, "HTTPSConnection") as https:
        with pytest.raises(ReportError, match="Invalid pytest result"):
            upload.upload(artifact, None)
        https.assert_not_called()


def test_duplicate_json_fields_are_rejected_before_upload(artifact):
    artifact.write_bytes(b'{"reportId":"old",' + artifact.read_bytes()[1:])
    with pytest.raises(ReportError, match="Duplicate"):
        upload.read_report(artifact)


def test_cli_version_matches_installed_distribution(monkeypatch, capsys):
    from importlib.metadata import version

    monkeypatch.setattr(sys, "argv", ["testimprint-pytest", "--version"])
    with pytest.raises(SystemExit) as exc:
        upload.main()
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == version("testimprint-pytest")
