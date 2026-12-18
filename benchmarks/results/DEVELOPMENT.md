# Development checkpoints

Local branch `feat/graphify-retrieval` starts at `7a8b1db`. Checks below ran on macOS 15.7.9 arm64 with CPython 3.14.3 and uv 0.9.30. Test counts describe the suite at that commit. The removal of embedding, hybrid and Mojo code also retired their tests. Compare retrieval results using fixed fixtures, not the number of tests.

| Milestone | Head | Reproduction and observation |
| --- | --- | --- |
| M0 | 88dfdaa | [Reference, cases and probe](BASELINE.md). 168 original tests, one skipped. 173 including characterization, one skipped. The reference lost both large exact matches and a typed caller. |
| M1 | 3491bde | [Adapter comparison](PROVIDER.md). Version 0.9.130 resolves the typed receiver with inferred confidence and the TS alias, leaving the dynamic call unresolved. Assembly alone loses parallel facts. |
| M2 | 09a2aa1 | Format 5, structural and lexical runtime, dependency lock and packaging. 93 tests passed. Installed the built wheel from a local wheelhouse with network denied and ran help, status, indexing and search. The default environment occupied 158 MiB here, or 502 MiB including optional language packages. |
| M3 | 3dfcdcd | Shared request, traversal and packing, CLI and compact MCP. All 113 tests passed in 18.084 s with networking blocked, including actual stdio initialization, discovery and calls. The diff and reuse fields were reserved for later steps. |

The M3 run used graphifyy 0.9.130, mcp 2.0.0, pydantic 2.14.4 and pydantic-settings 2.14.2. After dependency installation, the complete test command on this host was

```sh
sandbox-exec -p '(version 1) (allow default) (deny network*)' .venv/bin/python -m unittest discover -s tests -v
```

The Python fixture, with `--symbol pricing.discount --task refactor --include definition,callers,tests --budget 800`, gives the following evidence with abbreviated handles.

```text
definition pricing.py:1-2 pricing.discount [signature …]
def discount(total):
caller checkout.py:4 checkout.checkout explicit [location …]
  checkout.checkout → pricing.discount
test tests/test_checkout.py:4-5 tests.test_checkout.test_total inferred [location …]
  tests.test_checkout.test_total → checkout.checkout → pricing.discount
```

The next checkpoint covers separate Git snapshots, change and example ranking, language probes and freshness checks. Static test paths remain suggestions. None of these measurements quantify model usage.
