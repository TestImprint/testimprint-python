# TestImprint for pytest

[![pytest reporter](https://github.com/TestImprint/testimprint-python/actions/workflows/checks.yml/badge.svg)](https://github.com/TestImprint/testimprint-python/actions/workflows/checks.yml)

See which checkout test needed a retry, distinguish an expected failure from a skip, and keep parameterized cases separate. The plugin runs inside pytest and writes one JSON file on the controller, even with multiple workers. Uploading is a separate, optional command.

**1.0.0rc2** · Release candidate for 1.0.0 · Python 3.10 or later · pytest 9.0.3 or later in the 9.x series

## Upgrade from 0.1.0 or RC1

RC2 raises the minimum pytest version to 9.0.3 for the [temporary directory security fix](https://osv.dev/vulnerability/PYSEC-2026-1845). If your project pins pytest 8.4 or 9.0.0–9.0.2, update the pin and check your other plugins against pytest 9 before adopting RC2.

If you use reruns, upgrade `pytest-rerunfailures` to 16.7 or later in the 16.x series. [Version 16.7](https://pypi.org/project/pytest-rerunfailures/16.7/#changelog) fixes the pytest exit status when a test and its teardown both fail on the first attempt and the retry passes. The `demo` extra includes this requirement.

Install the source checkout or the local wheel in a fresh virtual environment. Check the installed version before switching your CI job.

```sh
python -m pip install ./testimprint_pytest-1.0.0rc2-py3-none-any.whl
testimprint-pytest --version
```

The existing pytest options, identity algorithm, JSON report and upload destinations remain compatible. Preserve your namespace, project, pytest root and parameter order. Since RC1, the uploader rejects duplicate JSON keys, unexpected diagnostic fields and inconsistent retry histories before it connects. Use the original file produced by the plugin for delivery retries. Test failures still determine the pytest exit code separately from upload success.

## Run the checkout demo

Use a fresh virtual environment. From the [source checkout](https://github.com/TestImprint/testimprint-python/tree/v1.0.0-rc.2), run these commands. No TestImprint account or browser is needed.

```sh
python -m pip install ".[demo]"
python -m pytest -q -n 2 examples/test_checkout.py --testimprint-report reports/checkout.json
```

Open `reports/checkout.json` or inspect the [synthetic example report](examples/checkout.report.json). The report ID, worker assignments and elapsed times can vary. Give each new run a fresh output path. The plugin refuses to overwrite an existing file.

```text
[testimprint] 3 passed, 2 skipped, 1 retry. Local report saved. Nothing uploaded.
```

| Checkout scenario | Interpretation |
| --- | --- |
| Shipping at $49.99 and $50.00 | Two passing cases with distinct IDs and anonymous dataset labels |
| International duties | One skipped test |
| Coupon discount | One expected failure, represented as skipped with `pytest.outcome=xfail` |
| Shipping quote | One passing result with a failed attempt followed by a pass |

If you already generate [JUnit XML](https://github.com/TestImprint/examples#try-testimprint), that workflow still works. This reporter additionally records pytest's expected-failure classification, xdist worker assignment and retry history for the same logical test.

## Use it in another test suite

Install the checkout with `python -m pip install .` or install the wheel built from it. The plugin loads through pytest's `pytest11` entry point. It stays idle until you specify an output path.

```sh
python -m pytest --testimprint-report reports/build-582-1-linux.json --testimprint-namespace shop-web
```

| Option | Meaning |
| --- | --- |
| `--testimprint-report PATH` | New JSON file. Missing directories are created. The filesystem must support hard links for atomic creation. |
| `--testimprint-namespace NAME` | A stable repository identifier. Use different values for unrelated suites sharing a workspace. Default is empty. |
| `--testimprint-project NAME` | Existing workspace project name or ID. Defaults to `TESTIMPRINT_PROJECT` when set. |
| `--testimprint-id ID` | Unique report ID. Defaults to `TESTIMPRINT_REPORT_ID` or a new UUID prefixed with `pytest:`. Use 1–200 ASCII letters, digits or characters from `._:/-`. |

### Test identity and retries

- **One logical test** gets one `pytest:` ID computed from the namespace, project, parent node path, function name and parameter indices. Scheduling a test on another worker preserves its ID. Use consistent project spelling, pytest root directory and parameter ordering. Reordering parameter values can reassign their historical results.
- **One execution** gets a new report ID per invocation. If you supply IDs, include a job attempt, matrix leg and shard identifier. Local pytest reruns stay in the same result. An upload retry should reuse the exact saved file, including its durations and original ID. Reusing an ID after editing or regenerating results can produce HTTP 409.
- **One final status** reflects the last attempt. Durations are in milliseconds and include setup, call and teardown for that attempt. A skipped final attempt remains skipped in the top-level result. Only passes, failures and errors can appear in the import format's `attempts` array.
- **pytest outcomes** map call failures to `failed`, fixture failures to `error`, expected failures to `skipped`, non-strict unexpected passes to `passed` and strict unexpected passes to `failed`. See `pytest.outcome` for the distinction. The report uses the supported `custom` framework.

### What the file contains

The report includes function names, an optional project, report and test identifiers, worker labels, status, durations and generic failure phases. Keep sensitive data out of names and explicit IDs. Parameter values and custom parameter IDs, paths, source code, exception text, captured output, tracebacks, custom properties and skip reasons are excluded. Review the file before sharing. Pytest's own console and other plugins have independent logging policies.

The reporter accepts up to 1,000 cases per report, 100 attempts per case and a 10 MiB file. Split larger runs into separate shards. Collection errors and interrupted runs produce no new report. Ordinary test failures still produce results and keep pytest's failure exit status. A reporter error fails the command. With `-x` or `--maxfail`, the file describes only the tests that ran.

## Upload a trusted report

TestImprint Cloud is in [private beta](https://testimprint.com/). An approved workspace needs a key with the `run` scope and a member with test execution and flow write permissions. Create it under **Settings → API Keys**. Supply it as `TESTIMPRINT_API_KEY` only to the trusted upload process.

```sh
testimprint-pytest upload reports/checkout.json --cloud
```

This posts to `https://app.testimprint.com/api/import`. It creates or reuses external tests and imports their results. A conflicting `TESTIMPRINT_API_URL` prevents the upload. For self-hosted development on the same machine, use a separate `TESTIMPRINT_LOCAL_API_KEY` and an explicit loopback port.

```sh
testimprint-pytest upload reports/checkout.json --local-port 3001
```

The local command targets `http://127.0.0.1:3001/api/import`. Neither mode follows redirects. For remote self-hosted installations, use the [TestImprint CLI](https://github.com/TestImprint/testimprint-javascript/tree/main/packages/cli) with the same JSON file.

The uploader checks the response ID and imported count. It prints `Imported 5 tests.` or `Already imported 5 tests.` for the demo. A refused or unconfirmed upload returns a nonzero exit code. After a timeout check the workspace and retry the same file if necessary. The upload's exit code indicates delivery. Use pytest's exit code for the test verdict.

In CI, keep credentials out of the test environment. Run the upload from a trusted job using a reviewed installation of this tool. Never process untrusted pull request artifacts in a privileged job. Use one clean artifact path per execution and preserve test failures when uploading results from failed jobs.

## Compatibility and support

| Component | Candidate scope |
| --- | --- |
| Python and pytest | Python 3.10+, pytest 9.0.3 through 9.x |
| Parallel workers | pytest-xdist 3.8+ through 3.x with the usual load scheduler |
| Reruns | pytest-rerunfailures 16.7 through 16.x |
| Destinations | Local JSON, approved Cloud workspace, local self-hosted server |

The reporter handles ordinary pytest tests and parameterization. Avoid repeated collection of the same item, `--dist=each`, subtests and custom runtest protocols. They can produce duplicate phases or incomplete histories, which the reporter rejects.

To test from source, install the demo extras, then run `python -m pytest -q`. The tests use subprocesses, loopback HTTP and simulated Cloud responses. To build a wheel and source distribution, run `uv build`.

[Report a bug](https://github.com/TestImprint/testimprint-python/issues) with a synthetic example, operating system, Python and pytest versions and relevant plugin versions. Remove credentials and customer data. Support for this candidate is best effort.

[MIT license](LICENSE) · [TestImprint](https://testimprint.com) · [More examples](https://github.com/TestImprint/examples)
