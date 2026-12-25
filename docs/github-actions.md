# GitHub Actions

`pipefault run` works as a CI step: the job fails when the exit code is not 0. In GitHub Actions, the report also appears on the run's summary page. This needs no token or extra permission, because pipefault writes to the file GitHub names in `GITHUB_STEP_SUMMARY`.

See also [configuration](configuration.md) and [scenarios](scenarios.md).

## Set it up

**pipefault is not on PyPI yet.** The example's `python -m pip install pipefault` line will not work until the first release.

1. Copy [the example workflow](../examples/github-actions/pipefault.yml) to `.github/workflows/pipefault.yml`.
2. Put `pipefault.yaml` in the repository root, with your pipeline and test data. Use synthetic data: do not commit real data.
3. Add a step that installs what your pipeline imports, where the comment says.
4. If the config is elsewhere, change the last step to `pipefault run -c path/to/pipefault.yaml`.

The workflow runs on pull requests and on pushes to `main`. It asks only for `contents: read`.

## Results

| Exit code | Job | Meaning |
|---|---|---|
| 0 | passes | No blocking failure. Warnings and skipped checks pass too, and so does a run where nothing was checked |
| 1 | fails | A blocking check failed, or your pipeline crashed, under a fault. Or a blocking drift check found drift |
| 2 | fails | Configuration error |
| 3 | fails | The pipeline fails on clean input |
| 4 | fails | pipefault or its environment failed |

A warning passes, so read the summary. To stop a check from blocking, set `blocking: false` on it:

```yaml
- type: unique
  columns: [order_id]
  blocking: false
```

This does not cover crashes: an exception from your function under a fault still fails the job, unless the scenario has `expect: rejection`.

**A job that ends with no report proves nothing.** pipefault catches exceptions and `sys.exit()`, but code that calls `os._exit()` or crashes in native code kills the process, and the exit code may even be 0. A configuration error, or a failure in pipefault itself, gives a short summary that says so.

## Summary size and full report

GitHub limits the size of a job summary. pipefault shortens a summary near 1,000,000 bytes and says so at the end. The full report is `report.md` in the run directory (`.pipefault/runs/<run id>/` by default, next to the config). The job log also holds the console report. The run directory is lost when the runner is removed. The example workflow does not upload it.

If the summary cannot be written, or earlier steps have filled it, pipefault prints a warning and keeps its exit code.

## Pull requests from forks

This job runs the code in the pull request, and a pull request from a fork is code from someone you may not trust.

- Never give this job secrets.
- Never give it write permission. Keep `permissions: contents: read`.
- Never change the trigger to `pull_request_target`, which runs with the base repository's rights.

The example also sets `persist-credentials: false`, so the checkout does not leave a token in the git configuration.
