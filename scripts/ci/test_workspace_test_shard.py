# LabWired - Firmware Simulation Platform
# Copyright (C) 2026 Andrii Shylenko
#
# This software is released under the MIT License.
# See the LICENSE file in the project root for full license information.
#
# Unit tests for the pr-workspace-tests shard driver and aggregator. These
# cover the PARSING and the CLASSIFICATION only — no cargo invocation — because
# a gate that mis-reads libtest output is the same false-green class the gate
# itself exists to close. Wired into pr-gate's pytest line in core-ci.yml.

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import workspace_test_aggregate as agg
import workspace_test_shard as shard


def assert_python_is_pinned_before_use(job):
    """A job that runs Python (a script, python/python3, pip) must set up 3.12 first."""
    import re
    uses_python = re.compile(r"(^|[\s;&|(])(python3?|pip3?)(\s|$)|\.py(\s|$)")
    pinned = False
    for step in job["steps"]:
        if step.get("uses", "").startswith("actions/setup-python@"):
            pinned = str(step.get("with", {}).get("python-version")) == "3.12"
            continue
        run = step.get("run") or ""
        if any(uses_python.search(line) for line in run.splitlines()):
            assert pinned, f"step {step.get('name')!r} runs Python before setup-python 3.12"


def core_workflow_jobs():
    root = Path(__file__).resolve().parents[2]
    return yaml.safe_load((root / ".github/workflows/core-ci.yml").read_text())["jobs"]


def test_core_pr_lanes_pin_the_existing_ubuntu_24_image_without_changing_nightly_lanes():
    jobs = core_workflow_jobs()
    for name in (
        "release-runner-contract", "fmt-autofix", "pr-default-members-lib",
        "pr-core-feature-off-tests", "pr-core-feature-off", "pr-gate", "pr-gate-warm", "apt-warm", "browser-layer",
        "pr-scheduler-observable", "xtensa-flash-boot", "pr-workspace-tests", "pr-cortex-m-perf-suites", "pr-ci-scripts-py313",
        "pr-workspace-tests-aggregate",
    ):
        assert jobs[name]["runs-on"] == "ubuntu-24.04"
    for name in ("integrity", "ci-runner-image", "full"):
        assert jobs[name]["runs-on"] == "ubuntu-latest"


def test_core_split_preserves_configuration_commands_and_read_only_cache():
    jobs = core_workflow_jobs()
    # Upstream (cc3fa7292 lineage) renamed the split: default-members lib tests,
    # FEATURE-OFF tests, and the fail-closed aggregate `pr-core-feature-off`.
    default = jobs["pr-default-members-lib"]
    feature_off = jobs["pr-core-feature-off-tests"]
    trigger = "github.event_name == 'pull_request' || github.event_name == 'workflow_dispatch'"
    for child in (default, feature_off):
        assert child["if"] == trigger
        assert child["runs-on"] == "ubuntu-24.04"
        # Feature-off runs its unit and integration suites back to back (~20 min).
        assert child["timeout-minutes"] == (45 if child is feature_off else 20)
        checkout = next(step for step in child["steps"] if step.get("uses") == "actions/checkout@v4")
        assert checkout["with"]["fetch-depth"] == 0
        rust = next(step for step in child["steps"] if step.get("name") == "Install Rust")
        assert rust["uses"] == "dtolnay/rust-toolchain@1.95.0"
        assert rust["with"]["components"] == "rustfmt, clippy"
        cache = next(step for step in child["steps"] if step.get("name") == "Cache dependencies")
        assert cache["uses"] == "Swatinem/rust-cache@v2"
        assert cache["with"] == {"shared-key": "core-pr-gate", "workspaces": ". -> target\n", "save-if": False}
        # Any step that runs Python must come after a setup-python pinned to 3.12.
        assert_python_is_pinned_before_use(child)
    # Clippy for the default members moved from the default child to pr-gate upstream.
    gate = {step.get("name"): step.get("run") for step in jobs["pr-gate"]["steps"]}
    assert gate["Clippy (default-members)"] == "cargo clippy --all-targets -- -D warnings"
    commands = {step.get("name"): step.get("run") for step in default["steps"]}
    assert commands["Unit tests (default-members lib)"] == "cargo test --lib"
    commands = {step.get("name"): step.get("run") for step in feature_off["steps"]}
    assert commands["Unit tests (labwired-core, FEATURE-OFF)"] == "cargo test -p labwired-core --lib"
    assert commands["AVR Nano golden survival"] == "cargo test -p labwired-core --test avr -- --nocapture avr_nano_golden_survival::"
    assert commands["Walk-deletion derivation (PR-fast structural arm)"].splitlines() == [
        "scripts/ci/cargo-test-nonvacuous.sh -p labwired-core --test esp -- esp32_classic_walk_differential::",
        "scripts/ci/cargo-test-nonvacuous.sh -p labwired-core --test session -- ordered_debug_metadata::",
    ]
    assert commands["Firmware survival (committed ELF fixtures, ~50 chips)"] == "cargo test -p labwired-core --test gates -- firmware_survival::"
    assert commands["BLE Pong fixture provenance (committed .ino ↔ .bin)"] == "cargo test -p labwired-core --test esp -- fixture_ble_pong_provenance::"
    assert commands["SoftDevice HLE (unit + conformance vectors, C ABI)"] == (
        "cargo test -p nrf-softdevice-hle --features capi\n"
        "cargo rustc -p nrf-softdevice-hle --features capi --crate-type cdylib\n"
    )


@pytest.mark.parametrize("default_result", ["success", "failure", "cancelled", "skipped", ""])
@pytest.mark.parametrize("feature_off_result", ["success", "failure", "cancelled", "skipped", ""])
def test_core_split_aggregate_fails_closed(default_result, feature_off_result):
    gate = core_workflow_jobs()["pr-core-feature-off"]
    assert gate["needs"] == ["pr-default-members-lib", "pr-core-feature-off-tests"]
    assert gate["if"].strip() in (
        "always() && (github.event_name == 'pull_request' || github.event_name == 'workflow_dispatch')",
        "${{ always() && (github.event_name == 'pull_request' || github.event_name == 'workflow_dispatch') }}",
    )
    step = gate["steps"][0]
    assert step["env"] == {
        "DEFAULT_MEMBERS_RESULT": "${{ needs.pr-default-members-lib.result }}",
        "FEATURE_OFF_RESULT": "${{ needs.pr-core-feature-off-tests.result }}",
    }
    completed = subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", step["run"]],
        env={**os.environ, "DEFAULT_MEMBERS_RESULT": default_result, "FEATURE_OFF_RESULT": feature_off_result},
        capture_output=True, text=True, check=False,
    )
    assert (completed.returncode == 0) == (default_result == feature_off_result == "success")


APT_ACTION = "./.github/actions/apt-install-cached"


def apt_action_run():
    root = Path(__file__).resolve().parents[2]
    action = yaml.safe_load((root / ".github/actions/apt-install-cached/action.yml").read_text())
    return "\n".join(step.get("run", "") for step in action["runs"]["steps"])


def apt_packages(job):
    return [step["with"]["packages"] for step in core_workflow_jobs()[job]["steps"]
            if step.get("uses") == APT_ACTION]


def test_cortex_m_perf_suites_run_on_prs_and_fail_on_any_red_suite():
    job = core_workflow_jobs()["pr-cortex-m-perf-suites"]
    assert job["if"] == "github.event_name == 'pull_request' || github.event_name == 'workflow_dispatch'"
    assert_python_is_pinned_before_use(job)
    run = next(step["run"] for step in job["steps"]
               if step.get("name") == "Cortex-M perf evidence, diagnostics and raw-profile suites")
    command = next(line for line in run.splitlines() if "-m unittest" in line).split()
    # All three suites in one unittest process, so any red test fails the step.
    assert {"test_cortex_m_perf_evidence", "test_cortex_m_perf_diagnostics",
            "test_cortex_m_raw_profiles"} <= set(command)
    assert "|| true" not in run and "continue-on-error" not in job


def test_cortex_m_pr_and_direct_entry_points_collect_each_control_once(monkeypatch):
    import runpy
    import types
    import unittest

    def identities(suite):
        for case in suite:
            if isinstance(case, unittest.TestSuite):
                yield from identities(case)
            else:
                yield case.id().split(".", 1)[1]

    job = core_workflow_jobs()["pr-cortex-m-perf-suites"]
    run = next(step["run"] for step in job["steps"] if "-m unittest" in step.get("run", ""))
    command = next(line.split() for line in run.splitlines() if "-m unittest" in line)
    modules = [word for word in command if word.startswith("test_")]
    loader = unittest.TestLoader()
    pr = list(identities(loader.loadTestsFromNames(modules)))

    # Collect the direct Core Identity invocation without executing its cases.
    calls = []
    monkeypatch.setattr(unittest, "main", lambda: calls.append(True))
    script = Path(__file__).with_name("test_cortex_m_perf_evidence.py")
    namespace = runpy.run_path(str(script), run_name="__main__")
    direct = list(identities(loader.loadTestsFromModule(types.SimpleNamespace(**namespace))))
    assert calls == [True]
    assert not loader.errors
    assert {name.split(".")[0] for name in pr} >= {
        "PerformanceControls", "CollectorOwnershipControls", "DiagnosticsControls", "RawProfileControls"
    }
    assert len(pr) == len(set(pr))
    assert sorted(pr) == sorted(direct)


def test_ci_scripts_also_run_on_python_313_with_the_same_files():
    jobs = core_workflow_jobs()
    leg = jobs["pr-ci-scripts-py313"]
    setup = next(step for step in leg["steps"] if step.get("uses", "").startswith("actions/setup-python@"))
    assert str(setup["with"]["python-version"]) == "3.13"
    names = [step.get("name") or step.get("uses") for step in leg["steps"]]
    assert names.index(setup.get("name") or setup["uses"]) < names.index("CI-script tests on Python 3.13")

    def files(run):
        return [token for token in run.split() if token not in ("\\", "-q", "-m", "-s", "-p", "python3", "pytest", "unittest", "discover")
                and ("test" in token)]

    gate = next(step["run"] for step in jobs["pr-gate"]["steps"]
                if step.get("name") == "Perf gate — every chip covered or waived")
    mine = next(step["run"] for step in leg["steps"] if step.get("name") == "CI-script tests on Python 3.13")
    # Same test files and commands as the 3.12 gate, so the legs cannot drift.
    assert "test_prepare_rv1103_modules.py" in files(gate)
    assert files(gate) and files(gate) == files(mine)
    assert "|| true" not in mine and "continue-on-error" not in leg


@pytest.mark.parametrize("job, changed, expected", [
    ("pr-ci-scripts-py313", "scripts/prepare-rv1103-modules.py", "run=true"),
    ("pr-ci-scripts-py313", "validation/test_registry_dir.py", "run=true"),
    ("pr-ci-scripts-py313", "examples/nrf52840-secure-boot-lab/test_make_packages.py", "run=true"),
    ("pr-ci-scripts-py313", "docs/README.md", "run=false"),
    ("pr-cortex-m-perf-suites", "scripts/perf/board_perf.py", "run=true"),
    ("pr-cortex-m-perf-suites", "docs/README.md", "run=false"),
    ("lab-smoke-from-source", "crates/core/src/lib.rs", "run=true"),
    ("lab-smoke-from-source", "docs/README.md", "run=false"),
    ("xiao-source-guest", "examples/stm32l475vet6-smoke/io-smoke.yaml", "run=true"),
    ("xiao-source-guest", "docs/README.md", "run=false"),
])
def test_scope_handles_large_diffs_and_git_failure(tmp_path, job, changed, expected):
    steps = core_workflow_jobs()[job]["steps"]
    scope = next(step["run"] for step in steps if step.get("id") == "scope")
    output = tmp_path / "output"
    # Match the first line with more than a pipe buffer still to write.
    fake_git = """
    git() {
        if [ "$BASE" = missing ]; then return 42; fi
        printf '%s\\n' "$CHANGED"
        printf 'docs/page-%06d.md\\n' {1..20000}
    }
    """
    cmd = ["bash", "-eo", "pipefail", "-c", fake_git + scope]
    env = dict(os.environ, GITHUB_OUTPUT=str(output), CHANGED=changed,
               EVENT="pull_request", BASE="base", BASE_SHA="base")
    subprocess.run(cmd, env=env, check=True, capture_output=True)
    assert output.read_text().splitlines() == [expected]
    output.unlink()
    result = subprocess.run(cmd, env=dict(env, BASE="missing", BASE_SHA="missing"), capture_output=True)
    assert result.returncode == 42
    assert not output.exists()


def test_workspace_cross_compiler_does_not_pull_unused_cxx_archives():
    steps = core_workflow_jobs()["pr-workspace-tests"]["steps"]
    install = next(
        step for step in steps
        if step.get("name") == "Add the C cross-compiler (OBD2 ECU firmware)"
    )
    # Installed through the shared action, which installs exactly the named
    # packages plus hard Depends: gcc-arm-none-eabi without the C++ archives.
    assert install["uses"] == APT_ACTION
    assert "gcc-arm-none-eabi" in install["with"]["packages"].split()
    assert "install -y --no-install-recommends $PACKAGES" in apt_action_run()


def test_cross_compiler_packages_are_seeded_on_main_and_restored_by_the_shards():
    jobs = core_workflow_jobs()

    # The shared action keys its cache by image, arch, the sorted package set
    # and month, in one fixed directory. apt-warm runs that same action on main
    # for every package set the PR jobs install, so each PR restores exactly
    # what main saved for its runner image (one key per package set).
    def key(packages):
        return tuple(sorted(packages.split()))

    restored = {key(p) for job in ("pr-workspace-tests", "pr-core-feature-off-tests")
                for p in apt_packages(job)}
    warm = jobs["apt-warm"]
    seeded = {key(p) for p in warm["strategy"]["matrix"]["packages"]}
    seed_steps = [step for step in warm["steps"] if step.get("uses") == APT_ACTION]
    assert len(seed_steps) == 1 and seed_steps[0]["with"]["packages"] == "${{ matrix.packages }}"
    assert restored and restored <= seeded
    assert warm["if"] == "github.event_name == 'push'"
    assert warm["runs-on"] == jobs["pr-workspace-tests"]["runs-on"] == "ubuntu-24.04"
    # The same package set the old seed carried.
    assert {"gcc-arm-none-eabi", "device-tree-compiler"} <= set(key(apt_packages("pr-workspace-tests")[0]))
    # Without the recommended archives.
    assert "--no-install-recommends" in apt_action_run()


# ── libtest output parsing ───────────────────────────────────────────────────

PASSING = """\
   Compiling labwired-core v0.21.0 (/w/crates/core)
    Finished `test` profile [optimized + debuginfo] target(s) in 0.12s
     Running tests/foo.rs (/w/target/debug/deps/foo-1234)

running 3 tests
test alpha ... ok
test beta ... ok
test gamma ... ok

test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 1.25s
"""

FAILING = """\
     Running tests/env.rs (/w/target/debug/deps/env-5678)

running 2 tests
test keeps_working ... ok
test prioritizes_failed_assertions ... FAILED

failures:

---- prioritizes_failed_assertions stdout ----
thread 'prioritizes_failed_assertions' (12296) panicked at crates/cli/tests/env.rs:1394:5:
assertion `left == right` failed

failures:
    prioritizes_failed_assertions

test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 2.56s

error: test failed, to rerun pass `-p labwired-cli --test env`
"""

VACUOUS = """\
     Running tests/empty.rs (/w/target/debug/deps/empty-0000)

running 0 tests

test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""

ALL_IGNORED = """\
     Running tests/bench.rs (/w/target/debug/deps/bench-0000)

running 2 tests
test bench_a ... ignored
test bench_b ... ignored

test result: ok. 0 passed; 0 failed; 2 ignored; 0 measured; 0 filtered out; finished in 0.00s
"""

WITH_SKIP = """\
     Running tests/world.rs (/w/target/debug/deps/world-0000)

running 1 tests
SKIP: iolink ELFs not built; build it: make -C examples/iolink-dido/firmware
test station_boots ... ok

test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.40s
"""


def test_parse_counts_and_duration():
    p = shard.parse_run(PASSING)
    assert (p["passed"], p["failed"], p["ignored"]) == (3, 0, 0)
    assert p["result_lines"] == 1
    assert p["duration_s"] == 1.25


def test_parse_failed_test_names_from_failed_lines():
    p = shard.parse_run(FAILING)
    assert p["failed"] == 1
    assert p["failed_tests"] == ["prioritizes_failed_assertions"]


def test_parse_skip_channel_is_visible_not_silent():
    p = shard.parse_run(WITH_SKIP)
    assert p["passed"] == 1
    assert any("SKIP:" in s for s in p["skips"])


def test_vacuous_and_all_ignored_are_distinguishable():
    # The vacuity contract: 0/0/0/0 is the empty-binary shape; ignored > 0 is a
    # suite that legitimately ran nothing.
    v = shard.parse_run(VACUOUS)
    assert (v["passed"], v["failed"], v["ignored"], v["filtered"]) == (0, 0, 0, 0)
    i = shard.parse_run(ALL_IGNORED)
    assert i["ignored"] == 2 and i["passed"] == 0


# ── shard assignment ─────────────────────────────────────────────────────────

def test_round_robin_covers_everything_exactly_once():
    runnable = [(f"pkg{c}", f"t{i}", "test") for i in range(10) for c in "ab"]
    runnable.sort()
    slices = [shard.shard_slice(runnable, k, 3) for k in (1, 2, 3)]
    flat = [e for s in slices for e in s]
    assert sorted(flat) == runnable
    # deterministic: same input, same split
    assert slices == [shard.shard_slice(runnable, k, 3) for k in (1, 2, 3)]


def _entry(pkg, tgt, kind="test"):
    return {"package": pkg, "target": tgt, "kind": kind, "exe": None, "cwd": "."}


def test_classification_rejects_stale_exclusion():
    cfg = {"shard_count": 3, "cross_build_excluded": [
        {"package": "p", "target": "ghost", "needs": "x", "reason": "y"}],
        "known_red": []}
    _, problems = shard.classify(cfg, [_entry("p", "real")])
    assert any("ghost" in p for p in problems)


def test_classification_rejects_known_red_without_a_target():
    cfg = {"shard_count": 3, "cross_build_excluded": [], "known_red": [
        {"package": "p", "target": "ghost", "test": "t", "issue": 1, "reason": "r"}]}
    _, problems = shard.classify(cfg, [_entry("p", "real")])
    assert any("ghost" in p for p in problems)


# ── cargo test's runtime environment, reproduced ─────────────────────────────

def test_test_env_sets_manifest_dir_and_bin_exes(tmp_path):
    exe = tmp_path / "debug" / "deps" / "cli_integration-abc"
    exe.parent.mkdir(parents=True)
    exe.touch()
    entry = {
        "package": "labwired-cli", "package_id": "pkg-cli",
        "target": "cli_integration", "kind": "test",
        "exe": str(exe), "cwd": "/w/crates/cli",
    }
    env = shard.test_env(entry, {"pkg-cli": [("labwired", "/w/target/debug/labwired")]})
    assert env["CARGO_MANIFEST_DIR"] == "/w/crates/cli"
    assert env["CARGO_BIN_EXE_labwired"] == "/w/target/debug/labwired"
    # tmpdir's parent resolves to the target dir — test_support's contract.
    assert Path(env["CARGO_TARGET_TMPDIR"]).parent == tmp_path
    assert Path(env["CARGO_TARGET_TMPDIR"]).is_dir()


def test_test_env_mangles_dashed_bin_names(tmp_path):
    exe = tmp_path / "debug" / "deps" / "t-1"
    exe.parent.mkdir(parents=True)
    exe.touch()
    entry = {"package": "p", "package_id": "p1", "target": "t", "kind": "test",
             "exe": str(exe), "cwd": "/w/p"}
    env = shard.test_env(entry, {"p1": [("my-tool", "/b/my-tool")],
                                 "other": [("nope", "/b/nope")]})
    assert env["CARGO_BIN_EXE_my_tool"] == "/b/my-tool"
    assert "CARGO_BIN_EXE_nope" not in env  # only same-package bins


# ── aggregation verdict ──────────────────────────────────────────────────────

def _write_report(root, k, targets, new_red=None, known_red_seen=None, hard=None):
    d = Path(root) / f"workspace-test-shard-{k}"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"shard-{k}.json").write_text(json.dumps({
        "shard": k,
        "shard_count": 3,
        "targets": targets,
        "hard_errors": hard or [],
        "new_red": new_red or [],
        "known_red_seen": known_red_seen or [],
    }))


def _target(pkg, tgt, status="pass", failed_tests=None, dur=1.0):
    return {
        "package": pkg, "target": tgt, "kind": "test", "status": status,
        "passed": 5 if status == "pass" else 4,
        "failed": 0 if status == "pass" else 1,
        "ignored": 0, "filtered": 0, "duration_s": dur,
        "failed_tests": failed_tests or [], "skips": [],
    }


def _cfg(known_red=None):
    return {"shard_count": 3, "cross_build_excluded": [], "known_red": known_red or []}


def test_missing_shard_report_is_a_failure_not_a_pass(tmp_path):
    _write_report(tmp_path, 1, [_target("p", "a")])
    _write_report(tmp_path, 2, [_target("p", "b")])
    failures, _, _, _ = agg.aggregate(tmp_path, _cfg())
    assert any("shard 3" in f and "NO REPORT" in f for f in failures)


def test_new_red_fails_and_names_the_test(tmp_path):
    for k in (1, 2, 3):
        _write_report(tmp_path, k, [_target("p", f"t{k}")])
    _write_report(tmp_path, 4, [])  # ignored: only shards 1..3 are expected
    failures, _, _, _ = agg.aggregate(
        tmp_path,
        _cfg(),
    )
    assert failures == []

    _write_report(tmp_path, 2, [_target("p", "t2")], new_red=[
        {"package": "p", "target": "t2", "test": "broke"}])
    failures, _, _, _ = agg.aggregate(tmp_path, _cfg())
    assert any("NEW RED" in f and "broke" in f for f in failures)


def test_known_red_still_failing_is_a_notice_not_a_failure(tmp_path):
    entry = {"package": "p", "target": "t1", "test": "flaky", "issue": 42, "reason": "r"}
    for k in (1, 2, 3):
        _write_report(tmp_path, k, [_target("p", f"t{k}")])
    _write_report(tmp_path, 1, [
        _target("p", "t1", status="fail", failed_tests=["flaky"])],
        known_red_seen=[{**entry}])
    failures, notices, _, _ = agg.aggregate(tmp_path, _cfg([entry]))
    assert failures == []
    assert any("#42" in n for n in notices)


def test_known_red_now_passing_is_stale_and_fails(tmp_path):
    # The ratchet that shrinks the allow-list: a fixed test must not keep its
    # entry, or the entry silently re-arms and swallows the next regression.
    entry = {"package": "p", "target": "t1", "test": "fixed", "issue": 42, "reason": "r"}
    for k in (1, 2, 3):
        _write_report(tmp_path, k, [_target("p", f"t{k}")])
    failures, _, _, _ = agg.aggregate(tmp_path, _cfg([entry]))
    assert any("STALE" in f and "#42" in f for f in failures)


def test_known_red_whose_target_never_ran_fails(tmp_path):
    entry = {"package": "p", "target": "ghost", "test": "t", "issue": 7, "reason": "r"}
    for k in (1, 2, 3):
        _write_report(tmp_path, k, [_target("p", f"t{k}")])
    failures, _, _, _ = agg.aggregate(tmp_path, _cfg([entry]))
    assert any("ghost" in f and "did not run" in f for f in failures)


# Literal nonvacuous-wrapper subprocess controls. Only the owned fake cargo and
# fake libtest executable run: no Rust compiler, package install or firmware.
@pytest.fixture
def nonvacuous_fixture(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    calls = tmp_path / "cargo-calls.jsonl"
    lists = tmp_path / "list-calls.jsonl"
    exe = tmp_path / "metadata-fixture-0123456789abcdef"
    exe.write_text(f"#!{sys.executable}\n" + r'''
import json, os, sys
with open(os.environ["FAKE_LIST_CALLS"], "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
count = int(os.environ["FAKE_IGNORED"] if "--ignored" in sys.argv else os.environ["FAKE_DECLARED"])
for index in range(count):
    name = f"fixture_{index}"
    if "--exact" not in sys.argv or name in sys.argv:
        print(f"{name}: test")
''')
    exe.chmod(0o700)
    cargo = bin_dir / "cargo"
    cargo.write_text(f"#!{sys.executable}\n" + r'''
import json, os, sys
with open(os.environ["FAKE_CARGO_CALLS"], "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
if "--no-run" in sys.argv:
    sys.stdout.write(os.environ["FAKE_MESSAGES"])
    sys.stderr.write("original cargo stderr\n")
    sys.exit(int(os.environ["FAKE_COMPILE_STATUS"]))
print("fake real test execution")
sys.exit(int(os.environ["FAKE_RUN_STATUS"]))
''')
    cargo.chmod(0o700)
    wrapper = Path(__file__).with_name("cargo-test-nonvacuous.sh")

    def invoke(*, messages=None, compile_status=0, run_status=0, declared=2, ignored=0,
               harness=("--nocapture",), reader_failure=False):
        if messages is None:
            messages = json.dumps({"reason": "compiler-artifact", "profile": {"test": True},
                                   "executable": str(exe)}) + "\n"
        if reader_failure:
            reader = bin_dir / "python3"
            reader.write_text("#!/usr/bin/env bash\necho 'owned diagnostic reader failed' >&2\nexit 7\n")
            reader.chmod(0o700)
        env = {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
               "TMPDIR": str(artifacts), "GITHUB_STEP_SUMMARY": "",
               "FAKE_CARGO_CALLS": str(calls), "FAKE_LIST_CALLS": str(lists),
               "FAKE_MESSAGES": messages, "FAKE_COMPILE_STATUS": str(compile_status),
               "FAKE_RUN_STATUS": str(run_status), "FAKE_DECLARED": str(declared),
               "FAKE_IGNORED": str(ignored)}
        args = ["--locked", "-p", "metadata-fixture", "--test", "ordered_debug_metadata"]
        result = subprocess.run(["bash", str(wrapper), *args, "--", *harness], env=env,
                                capture_output=True, text=True, timeout=5)
        read = lambda path: [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return result, read(calls), read(lists), list(artifacts.iterdir()), args

    return invoke


def test_nonvacuous_compile_failure_retains_original_rendered_error_and_status(nonvacuous_fixture):
    rendered = "\x1b[1merror[E0308]: mismatched types\x1b[0m\n --> ordered_debug_metadata.rs:25:50\n expected BTreeMap, found HashMap; Ω\n"
    messages = json.dumps({"reason": "compiler-message", "message": {"level": "error", "rendered": rendered}}) + "\n"
    result, calls, lists, artifacts, args = nonvacuous_fixture(messages=messages, compile_status=101)
    assert result.returncode == 101
    assert result.stderr == "original cargo stderr\n" + rendered
    assert calls == [["test", *args, "--no-run", "--message-format=json"]]
    assert lists == []
    assert artifacts == []


@pytest.mark.parametrize("status", [17, 130, 143])
def test_nonvacuous_diagnostics_never_replace_compile_failure_status(nonvacuous_fixture, status):
    result, calls, lists, artifacts, _ = nonvacuous_fixture(messages="not JSON\n", compile_status=status)
    assert result.returncode == status
    assert result.stderr == "original cargo stderr\n"
    assert len(calls) == 1 and lists == [] and artifacts == []


def test_nonvacuous_success_preserves_enumeration_roster_and_final_argv(nonvacuous_fixture):
    result, calls, lists, _, args = nonvacuous_fixture()
    assert result.returncode == 0
    assert calls == [["test", *args, "--no-run", "--message-format=json"],
                     ["test", *args, "--", "--nocapture"]]
    assert lists == [["--list", "--format", "terse"], ["--list", "--ignored", "--format", "terse"]]
    assert "2 declared, 2 executed by this invocation (0 ignored, run mode: default)" in result.stdout
    assert "fake real test execution" in result.stdout
    assert result.stderr == "original cargo stderr\n"


def test_nonvacuous_exact_filter_rejects_a_prefix_only_match(nonvacuous_fixture):
    result, calls, lists, _, _ = nonvacuous_fixture(harness=("--exact", "fixture_0_missing"))
    assert result.returncode == 1
    assert len(calls) == 1
    assert all("--exact" in args for args in lists)
    assert "contain ZERO tests" in result.stderr


def test_nonvacuous_exact_filter_accepts_the_named_test(nonvacuous_fixture):
    result, calls, _, _, _ = nonvacuous_fixture(harness=("--exact", "fixture_0"))
    assert result.returncode == 0
    assert len(calls) == 2
    assert "1 declared, 1 executed" in result.stdout


@pytest.mark.parametrize("declared,ignored,phrase", [(0, 0, "contain ZERO tests"), (2, 2, "EXECUTE NONE")])
def test_nonvacuous_empty_and_allignored_still_reject_before_execution(nonvacuous_fixture, declared, ignored, phrase):
    result, calls, lists, artifacts, _ = nonvacuous_fixture(declared=declared, ignored=ignored)
    assert result.returncode == 1
    assert phrase in result.stderr
    assert len(calls) == 1 and len(lists) == 2 and artifacts == []


def test_nonvacuous_missing_executable_still_fails_closed(nonvacuous_fixture):
    result, calls, lists, artifacts, _ = nonvacuous_fixture(messages="{}\n")
    assert result.returncode == 1
    assert "NO test executables" in result.stderr
    assert len(calls) == 1 and lists == [] and artifacts == []


def test_nonvacuous_success_still_propagates_final_test_status(nonvacuous_fixture):
    result, calls, _, _, _ = nonvacuous_fixture(run_status=23)
    assert result.returncode == 23
    assert len(calls) == 2



def test_nonvacuous_only_original_rendered_errors_are_emitted_in_order(nonvacuous_fixture):
    messages = [[], None, {"reason": "compiler-message", "message": []},
                {"reason": "compiler-message", "message": {"level": "warning", "rendered": "warning payload"}},
                {"reason": "compiler-artifact", "message": {"level": "error", "rendered": "unrelated payload"}},
                {"reason": "compiler-message", "message": {"level": "error", "rendered": None}},
                {"reason": "compiler-message", "message": {"level": "error", "rendered": "first original error\n"}},
                {"reason": "compiler-message", "message": {"level": "error", "rendered": "second original error\n"}}]
    text = "invalid JSON\n" + "\n".join(json.dumps(msg) for msg in messages) + "\n"
    result, calls, lists, artifacts, _ = nonvacuous_fixture(messages=text, compile_status=19)
    assert result.returncode == 19
    assert result.stderr == "original cargo stderr\nfirst original error\nsecond original error\n"
    assert len(calls) == 1 and lists == [] and artifacts == []


def test_nonvacuous_reader_failure_never_masks_original_cargo_failure(nonvacuous_fixture):
    result, calls, lists, artifacts, _ = nonvacuous_fixture(messages="{}\n", compile_status=41, reader_failure=True)
    assert result.returncode == 41
    assert "owned diagnostic reader failed" in result.stderr
    assert len(calls) == 1 and lists == [] and artifacts == []


@pytest.mark.parametrize("harness,executed,mode", [(("--ignored",), 1, "ignored"),
                        (("--include-ignored",), 2, "include-ignored"),
                        (("--ignored", "--include-ignored"), 2, "include-ignored")])
def test_nonvacuous_success_preserves_harness_modes(nonvacuous_fixture, harness, executed, mode):
    result, calls, _, _, args = nonvacuous_fixture(declared=2, ignored=1, harness=harness)
    assert result.returncode == 0
    assert calls[-1] == ["test", *args, "--", *harness]
    assert f"2 declared, {executed} executed by this invocation (1 ignored, run mode: {mode})" in result.stdout



def test_nonvacuous_original_internal_compiler_error_is_also_retained(nonvacuous_fixture):
    rendered = "error: internal compiler error: original compiler report\n"
    messages = json.dumps({"reason": "compiler-message", "message": {
        "level": "error: internal compiler error", "rendered": rendered}}) + "\n"
    result, calls, lists, artifacts, _ = nonvacuous_fixture(messages=messages, compile_status=101)
    assert result.returncode == 101 and result.stderr == "original cargo stderr\n" + rendered
    assert len(calls) == 1 and lists == [] and artifacts == []


def test_expensive_pr_workers_wait_for_source_gate():
    jobs = core_workflow_jobs()
    for worker in ("pr-default-members-lib", "pr-core-feature-off-tests",
                   "pr-workspace-tests", "pr-scheduler-observable", "xiao-source-guest"):
        assert jobs[worker]["needs"] == "pr-gate"
        assert "always()" not in jobs[worker]["if"]
    for aggregate in ("pr-core-feature-off", "pr-workspace-tests-aggregate"):
        assert "always()" in jobs[aggregate]["if"]


def test_owned_sync_runs_workspace_and_aggregate_together():
    jobs = core_workflow_jobs()
    shards = " ".join(jobs["pr-workspace-tests"]["if"].split())
    verdict = " ".join(jobs["pr-workspace-tests-aggregate"]["if"].split())
    assert verdict == f"always() && ({shards})"
    assert "github.repository == 'CrispStrobe/labwired-core'" in shards
    assert "github.event.pull_request.head.repo.full_name == github.repository" in shards
    assert "!github.event.pull_request.draft" in shards
    for prefix in ("merge/upstream-", "up/"):
        assert f"startsWith(github.head_ref, '{prefix}')" in shards
    for label in ("ci:full", "ci:workspace"):
        assert f"contains(github.event.pull_request.labels.*.name, '{label}')" in shards
        assert f"github.event.label.name == '{label}'" in shards
    assert "github.event.action != 'labeled'" in shards
    assert "github.event_name == 'workflow_dispatch' && inputs.run_workspace_shards == true" in shards


def test_fork_events_preserve_checks_without_inherited_timers():
    directory = Path(__file__).resolve().parents[2] / ".github/workflows"
    for path in directory.iterdir():
        if path.suffix not in {".yaml", ".yml"}:
            continue
        workflow = yaml.safe_load(path.read_text())
        # PyYAML resolves an unquoted on key as True.
        events = workflow.get("on", workflow.get(True))
        assert events and "schedule" not in events, path.name
        if path.stem in {"core-ci", "core-perf"}:
            assert {"push", "pull_request", "workflow_dispatch"} <= set(events)
            assert "main" in events["push"]["branches"]
            assert "ready_for_review" in events["pull_request"]["types"]
        if path.stem in {"core-nightly", "core-upstream-nightly", "core-board-ci",
                         "core-coverage-matrix-smoke", "core-arduino-matrix-smoke",
                         "core-onboarding-smoke", "core-coverage-weekly"}:
            assert "workflow_dispatch" in events, path.name


def test_fork_manual_lab_smoke_runs_without_pr_history():
    path = Path(__file__).resolve().parents[2] / ".github/workflows/core-nightly.yml"
    workflow = yaml.safe_load(path.read_text())
    assert set(workflow.get("on", workflow.get(True))) == {"workflow_dispatch"}
    steps = workflow["jobs"]["lab-smoke-from-source"]["steps"]
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    assert int(checkout.get("with", {}).get("fetch-depth", 1)) == 1
    assert all("if" not in step for step in steps)
    assert [step["run"] for step in steps if "run" in step] == [
        "cargo build -p labwired-cli --features event-scheduler",
        "scripts/ci/lab-smoke-from-source.sh target/debug/labwired",
    ]


def test_upstream_publication_is_separate_from_fork_validation():
    directory = Path(__file__).resolve().parents[2] / ".github/workflows"
    upstream = "github.repository == 'w1ne/labwired-core'"

    def jobs(name):
        return yaml.safe_load((directory / f"{name}.yml").read_text())["jobs"]

    docs = {s.get("name"): s for s in jobs("deploy-docs")["deploy"]["steps"]}
    for name in ("Prune superseded github-pages artifacts", "Build and Deploy"):
        assert docs[name]["if"] == upstream
    assert docs["Build docs on forks"]["if"] == upstream.replace("==", "!=")
    assert docs["Build docs on forks"]["run"] == "mkdocs build"
    catalog = {s.get("name"): s for s in jobs("publish-model-catalog")["publish"]["steps"]}
    assert catalog["Replace model-catalog branch contents"]["if"] == upstream
    assert "if" not in catalog["Build model catalog bundle"]
    for name in ("core-python-release", "publish-mcp-registry"):
        assert jobs(name)["publish"]["if"].startswith(upstream + " && ")


def test_imported_nightly_inherits_upstream_schedule_guard():
    root = Path(__file__).resolve().parents[2]
    workflow = yaml.safe_load((root / ".github/workflows/core-upstream-nightly.yml").read_text())
    jobs = workflow["jobs"]
    guard = "github.event_name != 'schedule' || github.repository == 'w1ne/labwired-core'"
    assert guard in jobs["release-runner-contract"]["if"]
    assert guard in jobs["pr-core-feature-off"]["if"]
    for name, job in jobs.items():
        if name not in {"release-runner-contract", "pr-core-feature-off", "report"}:
            assert job["needs"] == "release-runner-contract"
            assert "always()" not in job["if"]
            assert "workflow_dispatch" in job["if"]
