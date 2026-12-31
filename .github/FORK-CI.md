# Fork Actions policy

The fork runs checks on changes and by explicit dispatch. Keep inherited
cron triggers out of the workflow files. A job condition can skip a runner,
but the timer still creates a workflow run. Review trigger changes at each
upstream sync.

- Keep Core CI and Core Perf active. Draft PRs get lighter checks. Marking a
  PR ready starts normal qualification. Check existing runs for the exact
  commit before requesting any manual work. Main pushes retain their own
  checks and path filters.
- Core Perf selects PRs from the tested merge on open, synchronization,
  reopening and readiness. Changing labels does not request another matrix.
  A selected run must finish successfully. Only an explicit negative scope
  decision paired with a skipped measurement can pass without running it.
- Use manual dispatch for the inherited nightly, coverage, Arduino and
  onboarding suites when needed. Existing job conditions and optional
  hardware or private input requirements still apply.
- Leave the upstream auto-merge queue refresh and install canary disabled.
  Every job in both workflows requires the upstream repository.
- Main builds the documentation and model catalog without publishing them
  from the fork. Upstream Pages cleanup, branch replacement, PyPI upload and
  public MCP registry publication are restricted to the upstream repository.
  Keep the existing manual disable on the MCP publisher. Repository-local
  release workflows still require their explicit tags or manual inputs.

Run the fork policy tests with
`python3 -m pytest scripts/ci/test_workspace_test_shard.py -k 'fork or publication'`.
