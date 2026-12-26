# Init from data plan

Design: `docs/superpowers/specs/2026-12-26-init-from-data-design.md`. Built in one session, test first, with a reviewer at the end.

## Global constraints

- No data value in the config, the terminal or an error. Column names and paths are untrusted text: YAML-quoted in the file, `one_line` in the terminal.
- No new dependency. `pipefault init` without arguments writes the same bytes as before.
- Exit codes: 0 created, 2 a mistake or an existing file, 3 the function fails on clean input, 4 the environment.

## Tasks

1. **Run the clean input twice** (`runner.py`, `errors.py`). `run_clean_twice(pipeline: PipelineConfig, base_dir: Path) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]` gives the input and both outputs, using `_Pipeline`. A failure raises `PipelineError`, whose text has the exception type and line, and no message. Tests in `tests/integration/test_runner.py`.
2. **Guess the key and write the config** (`starter.py`). `find_keys(output, source) -> tuple[str, ...]`, empty if there is none, and `suggest(pipeline, source, first, second) -> Suggestion(text, keys, notes)`. The fault blocks are shared with `STARTER_CONFIG`. `config.py` gets `parse_config(text, shown) -> Config`, split from `load_config`. Tests in `tests/unit/test_starter.py`.
3. **The command** (`cli.py`). `init [FUNCTION] [DATA] [--engine]`. Tests in `tests/integration/test_cli_init.py`, one with Spark.
4. **Docs**: README usage, `docs/configuration.md`, `SECURITY.md`, CHANGELOG.

## Review focus

- A CSV written by pandas has a first column without a name: it must not become the key or break the YAML.
- Column names such as `yes`, `1e5`, `a: b`, `# x` or one with a line break: the config still loads, with the same names.
- Data or a config in another folder: the stored path works from the config's folder.
- The config already exists: the user's function never runs.
- A function that changes the frame it is given, or prints: the guess is still made from clean data.
