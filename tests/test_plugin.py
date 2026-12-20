"""Exercise the actual installed pytest entry point in fresh processes."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from testimprint_pytest.upload import read_report

DEMO = Path(__file__).resolve().parents[1] / "examples/test_checkout.py"


def run(directory, *args, expected=0, **settings):
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("TESTIMPRINT_", "PYTEST_"))
    }
    cmd = [sys.executable, "-m", "pytest", "-q", *args]
    process = subprocess.run(
        cmd,
        check=False,
        cwd=directory,
        env={**env, **settings},
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = process.stdout + process.stderr
    assert process.returncode == expected, output
    return output


def test_real_checkout_and_workers(tmp_path):
    (tmp_path / DEMO.name).write_bytes(DEMO.read_bytes())
    reports = []
    for mode, workers in (("single", "0"), ("parallel", "2")):
        output = tmp_path / "reports" / f"{mode}.json"
        text = run(
            tmp_path,
            "-n",
            workers,
            "--testimprint-report",
            output,
            TESTIMPRINT_API_KEY="synthetic",
            TESTIMPRINT_API_URL="https://invalid.test",
        )
        assert "3 passed, 2 skipped, 1 retry" in text and "Nothing uploaded" in text
        data = json.loads(output.read_bytes())
        assert data["framework"] == "custom"
        assert read_report(output) == (output.read_bytes(), data["reportId"], 5)
        reports.append(data)
        rows = data["results"]
        assert len({row["testId"] for row in rows}) == 5
        assert len({row["dataset"] for row in rows if "dataset" in row}) == 2
        by_title = {row["title"]: row for row in rows}
        retried = by_title["test_shipping_quote"]
        assert retried["status"] == "passed" and retried["retries"] == 1
        assert [a["status"] for a in retried["attempts"]] == ["failed", "passed"]
        props = {row["title"]: {p["name"]: p["value"] for p in row["properties"]} for row in rows}
        assert props["test_coupon"]["pytest.outcome"] == "xfail"
        assert props["test_international_duties"]["pytest.outcome"] == "skipped"
        if workers == "2":
            assert {p["pytest.worker"] for p in props.values()} == {"gw0", "gw1"}
    assert reports[0]["reportId"] != reports[1]["reportId"]
    assert [r["testId"] for r in reports[0]["results"]] == [
        r["testId"] for r in reports[1]["results"]
    ]


def test_retry_after_call_and_teardown_failures(tmp_path):
    (tmp_path / "test_checkout.py").write_text(
        textwrap.dedent("""
        import pytest

        attempts = 0

        @pytest.fixture
        def checkout():
            global attempts
            attempts += 1
            yield attempts
            if attempts == 1:
                raise RuntimeError("temporary teardown failure")

        @pytest.mark.flaky(reruns=1)
        def test_checkout(checkout):
            assert checkout == 2
    """)
    )
    output = tmp_path / "retry.json"
    run(tmp_path, "--testimprint-report", output)
    payload, _, count = read_report(output)
    assert count == 1
    (case,) = json.loads(payload)["results"]
    assert case["status"] == "passed" and case["retries"] == 1
    assert [a["status"] for a in case["attempts"]] == ["error", "passed"]
    assert case["attempts"][0]["message"] == "pytest teardown failed"


def test_errors_and_private_data(tmp_path):
    (tmp_path / "test_private_filename.py").write_text(
        textwrap.dedent("""
        import pytest

        @pytest.fixture
        def broken():
            raise RuntimeError("private-setup")

        @pytest.fixture
        def finalize():
            yield
            raise RuntimeError("private-teardown")

        def test_setup(broken): pass
        def test_teardown(finalize): pass

        @pytest.mark.xfail(reason="private-issue")
        def test_xpass(): pass

        @pytest.mark.xfail(strict=True, reason="private-strict")
        def test_strict_xpass(): pass

        @pytest.mark.parametrize("value", ["private-param"], ids=["private-id::method"])
        def test_checkout(value, record_property):
            print("private-output")
            record_property("password", "private-token")
            assert value == "private-assertion"
    """)
    )
    path = tmp_path / "report.json"
    run(tmp_path, "--testimprint-report", path, expected=1)
    raw = path.read_text()
    for private in ("private-", "private_filename", str(tmp_path), "password", "RuntimeError"):
        assert private not in raw
    rows = {row["title"].split()[0]: row for row in json.loads(raw)["results"]}
    assert rows["test_setup"]["status"] == rows["test_teardown"]["status"] == "error"
    assert rows["test_checkout"]["status"] == "failed"
    assert rows["test_xpass"]["status"] == "passed"
    assert rows["test_xpass"]["properties"][0]["value"] == "xpass"
    assert rows["test_strict_xpass"]["status"] == "failed"
    assert rows["test_strict_xpass"]["properties"][0]["value"] == "xpass-strict"


def test_stable_identity_and_scoping(tmp_path):
    path = tmp_path / "test_store.py"
    path.write_text(
        "class TestA:\n    def test_same(self): pass\n"
        "class TestB:\n    def test_same(self): pass\n"
    )
    ids = []
    destinations = [("store", "web"), ("store", "web"), ("store", "ios"), ("other", "web")]
    for index, (project, namespace) in enumerate(destinations):
        output = tmp_path / f"out-{index}.json"
        run(
            tmp_path,
            "--testimprint-report",
            output,
            "--testimprint-namespace",
            namespace,
            TESTIMPRINT_PROJECT=project,
            TESTIMPRINT_REPORT_ID=f"build:{index}",
        )
        data = json.loads(output.read_bytes())
        assert data["projectName"] == project and data["reportId"] == f"build:{index}"
        ids.append({row["testId"] for row in data["results"]})
    assert len(ids[0]) == 2 and ids[0] == ids[1]
    assert len(set.union(*ids)) == 6


def test_no_unrequested_writes_and_no_overwrite(tmp_path):
    (tmp_path / "test_ok.py").write_text("def test_ok(): pass\n")
    text = run(tmp_path, TESTIMPRINT_REPORT_ID="invalid id")
    assert "[testimprint]" not in text and not list(tmp_path.glob("*.json"))
    path = tmp_path / "report.json"
    path.write_text("previous")
    assert "already exists" in run(tmp_path, "--testimprint-report", path, expected=4)
    assert path.read_text() == "previous"


@pytest.mark.parametrize(
    "args, expected",
    [
        (["--testimprint-id", "bad id"], 4),
        (["--testimprint-project", "a" * 101], 4),
        (["-n", "2", "--dist", "each"], 1),
    ],
)
def test_invalid_or_ambiguous_execution(tmp_path, args, expected):
    (tmp_path / "test_ok.py").write_text("def test_ok(): pass\n")
    path = tmp_path / "out.json"
    run(tmp_path, "--testimprint-report", path, *args, expected=expected)
    assert not path.exists()


def test_aborted_collection_is_not_uploaded_as_success(tmp_path):
    (tmp_path / "test_missing.py").write_text('raise ValueError("fixture")\n')
    path = tmp_path / "out.json"
    run(tmp_path, "--testimprint-report", path, expected=2)
    assert not path.exists()
