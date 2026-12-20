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
