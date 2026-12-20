"""Turn pytest's phase reports into one import result per logical test."""

import hashlib
import json
import math
import re
from dataclasses import dataclass, field

MAX_TESTS = 1_000
MAX_ATTEMPTS = 100
MAX_BYTES = 10 * 1024 * 1024
REPORT_ID = re.compile(r"[a-zA-Z0-9._:/-]{1,200}")
PHASES = ("setup", "call", "teardown")


class ReportError(ValueError):
    """Safe message for the test runner or CLI."""


def identity(item, project, namespace):
    """Use parameter positions, never parameter values or user-supplied display IDs."""
    name = getattr(item, "originalname", None) or item.name.split("[", 1)[0]
    params = getattr(getattr(item, "callspec", None), "indices", {})
    key = [namespace, project, item.parent.nodeid, name, sorted(params.items())]
    digest = hashlib.sha256(json.dumps(key, separators=(",", ":")).encode()).hexdigest()
    # A function name helps users find the test. Keep dynamically generated names private.
    title = name if re.fullmatch(r"test[a-zA-Z0-9_]{0,140}", name) else "pytest case"
    if params:
        title += f" [case {digest[:10]}]"
    return "pytest:" + digest, title, bool(params)


@dataclass
class Attempt:
    phases: dict = field(default_factory=dict)
    duration: float = 0
    expectation: str = ""
    rerun: bool = False

    def record(self, report):
        phase, outcome = report.when, report.outcome
        if phase not in PHASES or phase in self.phases:
            raise ReportError(
                "Duplicate or unsupported pytest phase. Run each case once per report."
            )
        if outcome not in ("passed", "failed", "skipped", "rerun"):
            raise ReportError("Unsupported pytest outcome.")
        if not math.isfinite(report.duration) or report.duration < 0:
            raise ReportError("Invalid phase duration.")
        self.duration += report.duration
        if outcome == "rerun":
            self.rerun = True
            outcome = "failed"
        if hasattr(report, "wasxfail"):
            self.expectation = "xfail" if outcome == "skipped" else "xpass"
        elif isinstance(report.longrepr, str) and report.longrepr.startswith("[XPASS(strict)]"):
            self.expectation = "xpass-strict"
        self.phases[phase] = outcome

    def outcome(self):
        if not self.rerun and ("setup" not in self.phases or "teardown" not in self.phases):
            raise ReportError("Incomplete pytest attempt. No report written.")
        for phase in ("setup", "teardown", "call"):
            if self.phases.get(phase) == "failed":
                return ("failed" if phase == "call" else "error"), phase
        if "skipped" in self.phases.values():
            return "skipped", ""
        if self.phases.get("call") != "passed":
            raise ReportError("Missing pytest call result.")
        return "passed", ""

    def summary(self):
        status, phase = self.outcome()
        duration = round(self.duration * 1_000)
        if duration > 604_800_000:
            raise ReportError("Test exceeds seven days.")
        summary = {"status": status, "duration": duration}
        if phase:
            summary["message"] = f"pytest {phase} failed"
        return summary


@dataclass
class Case:
    title: str
    parameterized: bool
    worker: str
    attempts: dict = field(default_factory=dict)

    def record(self, report):
        index = getattr(report, "rerun", 0)
        if type(index) is not int or not 0 <= index < MAX_ATTEMPTS:
            raise ReportError("At most 100 attempts per test are supported.")
        self.attempts.setdefault(index, Attempt()).record(report)

    def result(self, test_id):
        if sorted(self.attempts) != list(range(len(self.attempts))):
            raise ReportError("Incomplete retry history.")
        ordered = [self.attempts[n] for n in range(len(self.attempts))]
        if ordered[-1].rerun or not all(previous.rerun for previous in ordered[:-1]):
            raise ReportError("Missing final outcome or duplicate execution.")
        history = [attempt.summary() for attempt in ordered]
        final = history[-1]
        props = {"pytest.outcome": ordered[-1].expectation or final["status"]}
        if self.worker:
            props["pytest.worker"] = self.worker
        result = {
            "testId": test_id,
            "title": self.title,
            "status": final["status"],
            "duration": final["duration"],
            "retries": len(ordered) - 1,
            "properties": [{"name": key, "value": value} for key, value in props.items()],
        }
        if self.parameterized:
            result["dataset"] = "case:" + test_id[7:17]
        if "message" in final:
            result["errorMessage"] = final["message"]
        if len(ordered) > 1:
            # TestImprint's attempt schema has no skipped status. The top-level
            # result still retains a final skip after a failed attempt.
            result["attempts"] = [a for a in history if a["status"] != "skipped"]
        return result


class Results:
    def __init__(self):
        self.cases = {}

    def add(self, report):
        fields = getattr(report, "testimprint_identity", None)
        if not fields:
            raise ReportError("Unsupported item or interrupted worker. No report written.")
        test_id, title, parameterized = fields
        worker = getattr(report, "worker_id", "")
        if not re.fullmatch(r"gw[0-9]{1,8}", worker or ""):
            worker = ""
        if test_id not in self.cases:
            if len(self.cases) >= MAX_TESTS:
                raise ReportError("Report exceeds 1,000 tests. Split the run into shards.")
            self.cases[test_id] = Case(title, parameterized, worker)
        self.cases[test_id].record(report)

    def collect(self):
        return [self.cases[key].result(key) for key in sorted(self.cases)]
