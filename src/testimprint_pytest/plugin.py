"""Local file output only. Upload credentials are never needed by pytest."""

import json
import os
import tempfile
import uuid
from collections import Counter
from pathlib import Path

import pytest

from .report import MAX_BYTES, REPORT_ID, ReportError, Results, identity


def pytest_addoption(parser):
    group = parser.getgroup("testimprint")
    group.addoption("--testimprint-report", metavar="PATH", help="Write a new local JSON report")
    group.addoption("--testimprint-id", metavar="ID", help="Unique execution and shard ID")
    group.addoption("--testimprint-project", metavar="NAME", help="TestImprint project")
    group.addoption("--testimprint-namespace", default="", help="Stable repository identifier")


def pytest_configure(config):
    output = config.getoption("testimprint_report")
    if output is None:
        return
    project = (
        config.getoption("testimprint_project") or os.getenv("TESTIMPRINT_PROJECT", "")
    ).strip()
    namespace = config.getoption("testimprint_namespace")
    if len(project.encode()) > 100:
        raise pytest.UsageError("TestImprint project name exceeds 100 bytes.")
    config.pluginmanager.register(Identity(project, namespace))
    if hasattr(config, "workerinput"):
        return
    report_id = config.getoption("testimprint_id") or os.getenv("TESTIMPRINT_REPORT_ID")
    if report_id is None:
        report_id = f"pytest:{uuid.uuid4()}"
    if not REPORT_ID.fullmatch(report_id):
        raise pytest.UsageError("Invalid TestImprint report ID.")
    path = Path(output).absolute()
    if os.path.lexists(path):
        raise pytest.UsageError("TestImprint output already exists. Choose a new report path.")
    config.pluginmanager.register(Writer(path, project, report_id))


class Identity:
    def __init__(self, project, namespace):
        self.project = project
        self.namespace = namespace

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_makereport(self, item, call):
        report = yield
        # A JSON-compatible field survives xdist's worker-to-controller transport.
        report.testimprint_identity = identity(item, self.project, self.namespace)
        return report


def write_once(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        tmp = Path(directory) / "result"
        tmp.touch(mode=0o600, exist_ok=False)
        tmp.write_bytes(content)
        # Install a complete file atomically without overwriting a previous run.
        os.link(tmp, path)


class Writer:
    def __init__(self, path, project, report_id):
        self.path, self.project, self.report_id = path, project, report_id
        self.results = Results()
        self.failure = None

    def pytest_runtest_logreport(self, report):
        if self.failure:
            return
        try:
            self.results.add(report)
        except ReportError as error:
            self.failure = str(error)

    def pytest_collectreport(self, report):
        if report.failed:
            self.failure = "Collection failed. No partial report written."

    def pytest_sessionfinish(self, session, exitstatus):
        if exitstatus not in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED):
            return
        terminal = session.config.pluginmanager.getplugin("terminalreporter")
        try:
            if self.failure:
                raise ReportError(self.failure)
            results = self.results.collect()
            if not results:
                raise ReportError("No completed tests. No report written.")
            data = {"framework": "custom", "reportId": self.report_id, "results": results}
            if self.project:
                data["projectName"] = self.project
            payload = json.dumps(data, indent=2).encode() + b"\n"
            if len(payload) > MAX_BYTES:
                raise ReportError("Report exceeds 10 MiB. Split the run into shards.")
            write_once(self.path, payload)
        except (ReportError, OSError) as exc:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            message = str(exc) if isinstance(exc, ReportError) else "Could not write report."
        else:
            counts = Counter(r["status"] for r in results)
            summary = ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))
            retries = sum(r["retries"] for r in results)
            noun = "retry" if retries == 1 else "retries"
            message = f"{summary}, {retries} {noun}. Local report saved. Nothing uploaded."
        if terminal:
            terminal.write_line(f"\n[testimprint] {message}")
