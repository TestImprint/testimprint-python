"""Send an existing report in a separate trusted process."""

import argparse
import http.client
import json
import os
import re
import sys
from pathlib import Path

from .report import MAX_BYTES, MAX_TESTS, REPORT_ID, ReportError

CLOUD = "app.testimprint.com"


def read_report(path):
    if not path.is_file():
        raise ReportError("Select a regular JSON report file.")
    with path.open("rb") as stream:
        payload = stream.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ReportError("Report exceeds 10 MiB.")
    data = json.loads(payload)
    if not isinstance(data, dict) or set(data) - {
        "reportId",
        "framework",
        "projectName",
        "results",
    }:
        raise ReportError("Expected a TestImprint pytest report.")
    report_id = data.get("reportId")
    if not isinstance(report_id, str) or not REPORT_ID.fullmatch(report_id):
        raise ReportError("Missing or invalid report ID.")
    results = data.get("results")
    if (
        data.get("framework") != "custom"
        or not isinstance(results, list)
        or not 1 <= len(results) <= MAX_TESTS
    ):
        raise ReportError("Expected a pytest report with 1 to 1,000 tests.")
    ids = set()
    for result in results:
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("testId"), str)
            or not re.fullmatch(r"pytest:[0-9a-f]{64}", result["testId"])
            or result["testId"] in ids
            or set(result)
            - {
                "testId",
                "title",
                "status",
                "duration",
                "retries",
                "properties",
                "dataset",
                "attempts",
                "errorMessage",
            }
        ):
            raise ReportError("Expected unique pytest results without raw diagnostics.")
        ids.add(result["testId"])
    return payload, report_id, len(ids)


def upload(path, local_port):
    payload, report_id, count = read_report(path)
    if local_port is not None and not 1 <= local_port <= 65535:
        raise ReportError("Choose a local port from 1 to 65535.")
    if local_port is None and os.environ.get("TESTIMPRINT_API_URL", "").rstrip("/") not in {
        "",
        "https://" + CLOUD,
    }:
        raise ReportError("TESTIMPRINT_API_URL conflicts with the Cloud destination.")
    variable = "TESTIMPRINT_LOCAL_API_KEY" if local_port is not None else "TESTIMPRINT_API_KEY"
    key = os.environ.get(variable, "").strip()
    if not re.fullmatch(r"[!-~]+", key):
        raise ReportError(f"Set {variable} in the upload process.")
    if key.encode() in payload:
        raise ReportError("The report contains the configured credential. Upload cancelled.")
    # Fixed destinations and http.client prevent redirection and proxy auto-discovery.
    if local_port is not None:
        connection = http.client.HTTPConnection("127.0.0.1", local_port, timeout=30)
    else:
        connection = http.client.HTTPSConnection(CLOUD, timeout=30)
    try:
        connection.request(
            "POST",
            "/api/import",
            body=payload,
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        if not 200 <= response.status < 300:
            hint = {
                401: " Check the key.",
                403: " Check workspace permissions.",
                409: " Check the destination and report ID. Use a fresh ID for a new execution.",
                413: " Split the run into smaller shards.",
            }.get(response.status, "")
            raise ReportError(f"Upload rejected (HTTP {response.status}).{hint}")
        try:
            receipt = json.loads(response.read(4 * 1024 * 1024))
        except (ValueError, RecursionError):
            raise ReportError("Unconfirmed upload. Check the workspace before retrying.") from None
        if (
            not isinstance(receipt, dict)
            or type(receipt.get("imported")) is not int
            or receipt.get("imported") != count
            or receipt.get("reportId") != report_id
            or type(receipt.get("duplicate")) is not bool
        ):
            raise ReportError("Unconfirmed upload. Check the workspace before retrying.")
        action = "Already imported" if receipt["duplicate"] else "Imported"
        return f"{action} {count} {'test' if count == 1 else 'tests'}."
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=["upload"])
    parser.add_argument("report", type=Path)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--cloud", action="store_true", help="Send to https://app.testimprint.com")
    target.add_argument(
        "--local-port", type=int, metavar="PORT", help="Send to 127.0.0.1 via HTTP"
    )
    args = parser.parse_args()
    try:
        print(upload(args.report, args.local_port))
    except ReportError as exc:
        print(f"[testimprint] {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        print(
            "[testimprint] Check the report, connection and workspace before retrying.",
            file=sys.stderr,
        )
        return 1
    return 0
