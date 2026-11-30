# Codex builder acceptance suite (v1.1.1)

This suite covers the v1.1.1 Codex builders: project managers, team leads, workers and senior users on Codex, each builder lane in its own private clone, the relay for a Codex agent's `ygg` calls, the receive step, quarantined boxes, Yggdrasil's own Codex sign-in and the upgrade from v1.0.0. It has four files: the builders, their clones, relay and receive step (`test_codex_builders.py`), the shared sign-in and the `ygg codex` commands (`test_codex_signin.py`), an ignored file in a box that survives a lane sync, the box feed and the next launch (`test_ac56.py`), and the upgrade rows that install state with v1.0.0 and continue with the build under test (`test_ac57_upgrade.py`).

The acceptance suites are frozen acceptance tests for the signed criteria. Each test carries an `ac` marker naming its criterion and a `release` marker, and `ac-table.md` lists the criteria and their tests. Don't edit a test to make a change pass; raise an issue instead (see [Contributing](../../docs/contributing.md)).

The tests drive `ygg` only through its command line, files, external commands and the recording fakes for Codex, Claude Code, `t3` and `gh`, and import no application code. `driver.py` extends the core suite's driver, and `stub.py` returns empty results for the stub run. AC-16, AC-25 and AC-28 run outside the suite on the real Codex CLI (the re-probe, `scripts/codex-reprobe`), so they have no tests here.

Run it from the top folder of the repository:

```bash
ACCEPTANCE_TARGET=real YGG_BIN="$(command -v ygg)" YGG_CORE_ROOT="$PWD" pytest tests/acceptance-v1-1-codex -q
```

- `YGG_V100_BIN` names an installed v1.0.0 `ygg`, for the upgrade rows of `test_ac57_upgrade.py`. Without it those rows are skipped. [Contributing](../../docs/contributing.md#running-the-tests) shows how to install v1.0.0 beside your development copy.
- `YGG_LEAK_DENYLIST` is not needed here.
- A few rows need tools of the host: `ps` for process checks, `os.mkfifo` for FIFO rows, and git with reftable support for the repository-format row. A row whose tool is missing is skipped with a message that names it.

A skipped row has not passed: count only rows pytest reports as passed. `ACCEPTANCE_TARGET=stub` runs the tests against empty results instead, to show that they don't pass on nothing; `stub-passes.md` records that no test passes there. `spec-gaps.md` lists criteria the suite could not test as written; it is empty.
