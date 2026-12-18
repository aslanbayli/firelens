# Contributing to FireLens

Small public source examples are especially useful. Report a [retrieval regression](.github/ISSUE_TEMPLATE/retrieval.yml) when an edge is missing, a target is wrong or a citation comes from an old snapshot. Use a [language fixture](.github/ISSUE_TEMPLATE/language_fixture.yml) to document syntax the current matrix misses.

Please look for an existing issue before opening a new one. Discuss large changes early, follow the [code of conduct](CODE_OF_CONDUCT.md) and use the [private security process](SECURITY.md) for access-control failures or suspected vulnerabilities.

## Set up a checkout

Use Python 3.14, Git and [uv](https://docs.astral.sh/uv/). Start a focused branch on your fork.

```sh
git switch -c feat/short-description
uv sync --frozen
uv run --frozen --offline python -m unittest discover -s tests -v
```

Optional dependencies require a separate install. CI exercises the full language selection, including the separately licensed [Pascal grammar](THIRD_PARTY.md), and a headless UI check.

```sh
uv sync --frozen --extra languages --extra pascal
uv run --frozen --offline --extra languages --extra pascal python -m unittest discover -s tests -v
uv sync --frozen --extra ui
uv run --frozen --offline --extra ui python -m unittest discover -s tests -p ui_smoke.py -v
```

## What to test

- Build small fixtures in temporary repositories. Use a temporary data directory outside the source tree. Keep private paths, real client settings, account data, model conversations and generated indexes out of reports.
- Record the expected declaration, range, directed call site and reason for a link before extracting the graph. Add an unrelated same-name symbol or shadowing example. Change or remove the target. Compare incremental results with a clean build.
- For a stale result, include the sequence of edits, Git staging operations, request fields and expected source view. Replace real receipts with names such as `first` and `second`. Check forced expansion and an ordinary request without a parent.
- Verify interface changes over both CLI and MCP. Check the full serialized response, including tiny budgets, Unicode, pagination and cancellation. Preserve native tool access.
- Benchmark performance changes using the [reproduction guide](benchmarks/README.md). Separate cold setup from warm requests. Keep provider usage, encoded payloads and estimates in separate fields.

## Implementation boundaries

Use simple Python, small functions and the standard library where it suffices. Keep SQL inside storage classes. Let the CLI, MCP server and optional UI share the runtime. Pass only approved source bytes to the pinned Graphify worker. Keep network access and model calls out of retrieval. Never execute code from the repository being inspected.

When updating Graphify, verify the release and wheel hash, renew notices, compare normalized facts, run the language and mutation matrix, and install both distributions in clean environments. Document regressions and invalidate caches when extraction or source policy changes.

## Pull requests

Keep each commit focused. Write a concise Conventional Commits subject and a body explaining the reason for the change. Include the issue, a minimal reproduction, commands and results, known misses, and any compatibility, data format, security or performance impact. Update the README when behavior changes.

Contributions are licensed under the [Apache License 2.0](LICENSE.md).
