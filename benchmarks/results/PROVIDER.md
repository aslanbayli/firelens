# Structural provider comparison

The control environment used CPython 3.14.3 on macOS 15.7.9 arm64. The published graphifyy 0.9.130 wheel was 2,233,922 bytes, SHA-256 2c591e202f0b90f5f48cd29243ecbd064673795af09d38e911c3747d38b24846. Installing the [31 pinned distributions](../graphify-control.txt) into a new uv venv took 0.73 s and 118 MiB on disk on this host with local and network caches. No integrations were installed. These measurements exclude the later SQL and R extras and the MCP server.

Reproduce using the current project environment, with an archive containing just the tracked control checkout. On macOS prefix the Python commands with `sandbox-exec -p '(version 1) (allow default) (deny network*)'` to deny networking after setup.

```sh
control=$(mktemp -d)
git archive 7a8b1db | tar -xf - -C "$control"
.venv/bin/python -m benchmarks.compare_graphs --control "$control"
.venv/bin/python -m unittest discover -s tests -p test_graphify_provider.py -v
```

[The measured results](provider.json) include a cumulative child RSS high-water mark (maximum child, not simultaneous sum), worker CPU, and wall time for the adapter. Each input is a private copy. The upstream control runs extract, directed assembly, and graphify update --no-cluster. For the archived application all four stages receive the same 73 Python files. The v4 baseline additionally indexes documentation text.

All four fixture call sets agree across stages. The original v4 Python path resolved checkout and its indirect test, missed the type-bound call, and ignored TypeScript. Graphify resolved the re-export and the receiver, including FireLensRuntime.index_repository at line 69, at extraction. It emitted no call for the unknown receiver. FireLens retains that unresolved site and labels the typed link as inferred. Line-only upstream records require syntax-based range recovery.

The real tree differs across stages. Graphify extraction reported 1,586 calls, directed assembly 1,407 and CLI 1,410. FireLens retained 1,676 distinct call records after adding repeated sites from also_seen and filtering invalid or external endpoints. An assembled edge alone can lose sites or other relations on the same endpoints. These totals count records with different representations, not correctness. No full-tree parity or token reduction is established.
