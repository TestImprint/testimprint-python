"""Boundary conditions that are impractical to exercise in a full pytest run."""

from types import SimpleNamespace

import pytest

from testimprint_pytest.report import ReportError, Results


def phase(name, outcome, index=0, case=0):
    return SimpleNamespace(
        testimprint_identity=(f"pytest:{case:064x}", "test_example", False),
        when=name,
        outcome=outcome,
        duration=0.125,
        rerun=index,
        longrepr=None,
    )


def test_retry_then_skip_retains_the_earlier_failure():
    results = Results()
    for index, outcome in enumerate(["rerun", "skipped"]):
        for step in ["setup", "call", "teardown"]:
            results.add(phase(step, outcome if step == "call" else "passed", index))
    (case,) = results.collect()
    assert case["status"] == "skipped"
    assert case["duration"] == 375 and case["retries"] == 1
    assert [a["status"] for a in case["attempts"]] == ["failed"]


def test_incomplete_and_oversized_reports_are_rejected():
    results = Results()
    results.add(phase("setup", "passed"))
    with pytest.raises(ReportError, match="Incomplete"):
        results.collect()
    for n in range(1, 1_000):
        results.add(phase("setup", "passed", case=n))
    with pytest.raises(ReportError, match="1,000 tests"):
        results.add(phase("setup", "passed", case=1_000))
    with pytest.raises(ReportError, match="100 attempts"):
        results.add(phase("setup", "passed", index=100))


def test_unresolved_retry_is_never_a_final_outcome():
    results = Results()
    results.add(phase("setup", "rerun"))
    with pytest.raises(ReportError, match="Missing final"):
        results.collect()


def test_output_write_fails_closed(tmp_path):
    from testimprint_pytest.plugin import write_once

    artifact = tmp_path / "results.json"
    write_once(artifact, b"first")
    with pytest.raises(FileExistsError):
        write_once(artifact, b"second")
    assert artifact.read_bytes() == b"first"
    assert list(tmp_path.iterdir()) == [artifact]
