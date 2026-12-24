# pipefault

The specification calls this project Faultline. That name is taken on PyPI, so the package, import and command are `pipefault`.

A local-first tool that injects reproducible data faults into a pipeline's input, runs the user's transformation, and reports whether its data contracts still hold. It also benchmarks drift detectors.

- Requirements: `PROJECT_SPEC.md`
- Design, which wins where it deliberately differs from the spec: `docs/superpowers/specs/2026-12-24-foundation-design.md`
- Decisions: `docs/adr/`

## Rules that are easy to break

- **Commits and pull requests carry no AI attribution.** No `Co-Authored-By`, no "Generated with" line.
- Never report a failure, skip or error as a pass. Never claim a check ran unless you ran it and saw the result.
- Never modify the user's input file. Never use the global random state.
- Synthetic data only. No employer or customer data, credentials or cloud workspaces.
- Reports and logs contain no data values by default.
- A new runtime dependency needs the orchestrator's agreement and a reason in the pull request.

## Working method

1. The main session runs on Opus. It owns architecture, `config.py`, `models.py`, `runner.py`, `cli.py`, integration and final review.
2. Bounded tasks go to the Sonnet agents in `.claude/agents/`. Each brief names the files owned, the design section and the acceptance tests. Two agents never edit the same file at once.
3. Test first: write the test, watch it fail for the right reason, make it pass, then tidy.
4. `quality-reviewer` reads the integrated diff before each pull request. The orchestrator checks its findings before acting on them.
5. One branch and pull request per slice. `main` always passes. The maintainer merges.
6. Commit subjects follow Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).

Token-saving tools (RTK, Ponytail) never justify skipping validation. Before a pull request, run the whole suite, lint and type checks, whatever a plugin's rules say about narrow checks. Before then, the narrowest relevant test is fine.

## Agent report format

- Files changed
- Tests run: the exact command and the observed result, including the failing run before the change
- Assumptions made
- Unresolved issues, or "none"

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -e . --group dev   # once; needs pip 25.1+
.venv/bin/pytest                    # or a single path while iterating
.venv/bin/mypy
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

Use the project's `.venv`, never the system or Anaconda Python. Spark tests (Milestone 4) need Java 17, 21 or 25.
