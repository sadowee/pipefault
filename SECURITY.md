# Security

## Reporting a problem

Please report security problems privately: on the repository's **Security** tab, choose **Report a vulnerability**. Do not open a public issue. Fixes go into the newest release.

## What to expect from pipefault

- It imports and runs the Python function named in the config, or given to `pipefault init`, with your permissions. That is its purpose, not a vulnerability. Run it only on code and configs you trust.
- Reports leave out data values by default. If a value from your data appears in a report without `--include-error-messages`, please report it as a security problem. Column names, your settings and the location of errors are included on purpose.
- `pipefault run -i` shows rows of your data on the screen, because you asked to see them. It saves them nowhere. If one appears in a report, please report that too.
- It makes no network connections of its own. With `engine: spark`, the Spark it starts listens only on your own computer (127.0.0.1). If your own code starts Spark, its log, which can quote data, and its network settings are up to your code.
