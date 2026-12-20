# FireLens

Local code search for coding agents. Trace callers, find related tests, and inspect Git changes within a context budget. [Graphify](https://github.com/Graphify-Labs/graphify) extracts the code graph. FireLens selects evidence for the task, cites the original source, and lets you reopen it.

[![A SQLite change, its caller, and a test that never names the changed method](benchmarks/media/migration.gif)](benchmarks/media/migration.cast)

[Replay this example](benchmarks/demo.py) on [FireLens 1.0.0](https://github.com/aslanbayli/firelens/tree/7a8b1dbceffb334048be85f92c2359bd67693079). The recording shows selected CLI output. A change to `_ensure_column` leads through `initialize` to a migration test. The final request opens the test body. No model was used.

## Try it from this checkout

This is the unreleased 2.0 branch. From its root, use [uv](https://docs.astral.sh/uv/) and Python 3.14 on macOS or Linux.

```sh
uv tool install --python 3.14 .
firelens context --symbol SQLiteIndexStore.promote --task refactor --budget 800
```

The first request creates a local index. Look for the call from `index_to_sqlite` and the test path through `GenerationTests.build`. Follow a printed reference with `firelens context --ref HANDLE --detail implementation`. A static test path suggests what to check. Run the tests to verify behavior.

If your shell cannot find the command, the executables are in `uv tool dir --bin`. Prefer a project environment with the checked-in dependency lock? Run `uv sync --frozen`, then use `uv run --frozen --offline firelens` in place of `firelens`.

[Opt into a client](#project-client-setup) or keep using the CLI. Remove project registrations before running `uv tool uninstall firelens`. The uninstall preserves your local indexes.

[Default language checks](benchmarks/results/LANGUAGES-DEFAULT.md) · [Optional grammars](benchmarks/results/LANGUAGES.md) · [Measured results and misses](benchmarks/results/DEVELOPMENT.md) · [Reproduction guide](benchmarks/README.md) · [Migration](#upgrading-from-1x)

## Choose an anchor

Run commands from the project you want to inspect. Use ordinary file reads or `rg` for a known literal or a cheap one-file lookup. FireLens is most useful when you need to follow relationships across files.

```sh
firelens context --symbol IndexService.index_repository --task refactor
firelens context --at app/core/runtime.py:62 --include definition,callees
firelens context --query 'parse gitignore' --task understand
firelens context --literal max_file_size --path app/indexing
firelens context --queries parse_gitignore is_gitignored --task understand --budget 2400
firelens context --task understand --query app/storage/database.py --detail outline
firelens context --diff staged --budget 2000
firelens context --diff worktree --untracked --json
```

Give exactly one of `--symbol`, `--at`, `--query`, `--queries`, `--literal`, `--diff` or `--ref`. Locations are repository-relative with one-based line numbers. `--repository` defaults to the current directory. `--path` narrows the anchor to a file or directory. Related evidence can come from elsewhere inside the authorized project.

| Task | What to expect |
| --- | --- |
| `locate` (default) | A definition or a short list of alternatives |
| `refactor` | Call sites, references and possible tests |
| `test` | Tests connected by up to two incoming calls, plus callers |
| `debug` | Source near a failing line, direct callees, tests and callers |
| `review` | Changes, affected definitions and downstream evidence, including prior callers of deleted symbols |
| `implement` | Related implementations, base types and examples in the same scope |
| `understand` | Short implementation or focused excerpt, with a sample of callers, callees, tests and bases. A module can show its public outline and imports |

Override a preset with `--include definition,callers,tests`. The other groups are `callees`, `references`, `imports`, `bases` and `changes`. A minimal anchor remains for navigation. A diff selects `review` automatically.

### Find an implementation or exact usage

With `--query`, use a few distinctive words. FireLens checks exact names first. On multiword questions it compares declaration names, file paths and matching lines. Names split at underscores and camel-case boundaries. Limited English plural, `-ed` and `-ing` variants help match words such as “rounding” and `round`. A sufficiently clear name match can lead to callers and tests. Tied candidates, weak matches and requests for documentation stay unexpanded. A `name match` identifies a likely subject. It does not prove the declaration implements the behavior in question.

When a keyword list names several identifiers, FireLens keeps the original spellings and ranks matching passages across files. It can recognize neighboring name parts written in a different case style. A `path match` points to a filename and carries no claim about a call or a definition. For separate answers about several symbols, use `--queries`.

Use `--literal` for case-sensitive occurrences, including repeated calls inside one function. Identifiers match whole words. Other text matches a fixed single-line substring. Results include comments and strings. Scope is limited to eligible indexed files, so a miss cannot rule out dynamic uses or occurrences in ignored files. Results show up to 200 matching **lines**, with a cursor when a page fills. `--detail location` omits the source. The same lookup handles an unresolved code-shaped identifier such as `trace_label` in `query` or `symbol`. Use `literal` explicitly to get mentions even when a definition exists.

Use `--queries` for two to five independent `query` values. They share a single verified snapshot, path filter, task, detail and overall budget. Allow at least 128 units per query plus 48 for framing. The remainder is split equally. Results are in input order. For a continuation, use the individual `--query`, its displayed per-query budget, the same options and its cursor. Supply a receipt only with an individual lookup. A subsequent request checks source freshness again.

### Read a result

- `explicit` marks a directly extracted relationship. `inferred` marks a resolved link or a static test suggestion. A caller's displayed line is its call site. JSON also gives the enclosing declaration range.
- `ambiguous` returns alternatives without exploring a guessed definition. Choose a path, location or reference. Text and typo matches are candidates. A test filename hint is labeled separately.
- `partial` can mean reduced detail, a parser warning, a weak match or more results. Check the annotations. Traversal stops after two test hops, 20 distinct neighbors per node across requested directions and 100 expanded nodes. A missing edge says little about dynamic dispatch.
- `no_match`, `unsupported` or `unavailable` are cues to try a narrower identifier, native search or a direct read. For a trace beyond the indexed source, try `--query` with distinctive identifiers. If a handle is `stale`, repeat the original lookup.

Choose `--detail location`, `signature`, `outline`, `excerpt` or `implementation`. With `understand`, `auto` prefers complete declarations of up to 32 lines. Supporting excerpts can include uses of a call result, a possible field assignment, test inputs and assertions. These lines may be nonconsecutive. Follow the printed numbers or the JSON `lines` array. A test path is a static suggestion. A candidate field assignment is a text match. On a line lookup, automatic detail includes the surrounding condition when space permits. Asking for callers or tests in `locate` also shows the relevant source lines. Use explicit `include` groups for more neighbors, or reopen a single `ref` with `detail=implementation` for its full source. A large exact hit retains its location and reference. If the path itself exceeds the budget, `overflow` returns the handle so you can increase the budget.

The default budget is 1,600 estimated tokens. Valid budgets range from 128 to 8,192. FireLens measures the entire rendered text or CLI JSON, including the final newline, using UTF-8 bytes divided by three and rounded up. It enforces an independent 64 KiB ceiling. Actual tokenizer counts can differ. Client wrappers, model input and tool schemas are outside this budget.

Use `--json` for scripting. Each item includes `group`, `detail` and `ref`. JSON preserves fully qualified names when the text view shortens repeated directory prefixes. Batches return `results` and `budget_each`. Copy a returned `cursor` into the **same** request to continue. A reference starts a new request. For a long implementation, repeat the reference request with its cursor to page through the body. After a snapshot change, restart pagination.

### Inspect Git changes

`--diff staged` compares local HEAD with raw index blobs. `--diff worktree` compares HEAD with the tracked working tree, including staged and unstaged changes. Add `--untracked` only when you want nonignored new files. A new repository starts from an empty baseline. Run from the worktree root.

Deleted declarations and their callers carry a `HEAD` label. Expanding a review reference rechecks the original Git view. A unique unchanged file move can be shown as a rename. Other moves may appear as an addition and a deletion. Binary, oversized, unsupported and unparseable inputs can limit the review. Git history is optional for ordinary lookups.

## Project client setup

Installation leaves client settings alone. From a project root, preview **one** integration. Append `--apply` only after inspecting the proposed change. The helper prints the inserted or removed fragment and its byte offset so unrelated configuration stays private.

| Client | Preview | Destination and verified behavior |
| --- | --- | --- |
| Codex | `firelens client install codex` | `.codex/config.toml`. Codex discovered the enabled stdio server in a trusted project. |
| Claude Code | `firelens client install claude` | `.mcp.json`. Claude detected the project server and requested its normal approval. |
| Cursor | `firelens client install cursor` | `.cursor/mcp.json`. The generated stdio command was tested with an MCP client. Cursor discovery is unverified. |
| Pi | `firelens client install pi` | `.pi/skills/firelens/SKILL.md`. Pi discovered the CLI skill. |
| OpenCode | `firelens client install opencode` | `opencode.json` or an existing `opencode.jsonc`. OpenCode connected over stdio. |

```sh
firelens client install codex
firelens client install codex --apply
firelens client uninstall codex
firelens client uninstall codex --apply
```

Substitute the client you chose in both commands. Add `--mode skill` for an optional CLI skill on Codex, Claude Code, Cursor or OpenCode. Keep `firelens` on the client's PATH for skills. For a separate MCP installation, provide `--executable /absolute/path/to/firelens-mcp`. Repeat the same mode and executable when removing it.

For Claude Code and Codex, optional project instructions suggest FireLens for cross-file behavior and native tools for exact searches and simple reads. This is separate from server registration. It cannot guarantee that a client will select MCP. Preview the block in `CLAUDE.md` or `AGENTS.md` with one of these commands.

```sh
firelens client install claude --mode guidance
firelens client install codex --mode guidance
```

Add `--apply` to install it. Use `uninstall` with the same client and mode to preview removal. An edited or duplicated block will be left in place. The [client trials](benchmarks/results/AGENT-RETRIEVAL.md) distinguish available tools from actual use. For a specific question, you can explicitly request “Start with FireLens MCP to find the implementation and its test. Read any missing lines directly.”

For Cursor, run `firelens client install cursor --apply` in the project you open in the editor. Check that `firelens` is enabled in Cursor's MCP settings and that `firelens_context` is available. The optional skill goes in `.cursor/skills/firelens/SKILL.md`.

The helper writes project files only. Review machine-specific absolute paths before sharing those files. Reinstalling an identical entry is a no-op. A conflicting or unsafe configuration is left untouched. Client trust and approval remain under your control. [Checked client versions](benchmarks/results/clients.json) describe registration checks in disposable projects. The separate live benchmark uses fresh read-only conversations.

### Manual MCP configuration

Launch `firelens-mcp` as a stdio process. Set `FIRELENS_ALLOWED_ROOTS` in the launch environment to absolute project directories separated by `:` on macOS and Linux. Otherwise the launch directory is the sole allowed root. With one bound root you may omit `repository`. With multiple roots, supply an absolute path under an allowed root.

The default tool is `firelens_context`. Use the CLI fields in snake case and lists for `include` and `queries`. Each example below is a separate request.

```json
{"query":"parse gitignore","task":"understand"}
```

```json
{"literal":"max_file_size","path":"app/indexing"}
```

```json
{"queries":["parse_gitignore","is_gitignored"],"task":"understand","budget":2400}
```

```json
{"symbol":"IndexService.index_repository","task":"refactor","include":["definition","callers","tests"],"budget":800}
```

A result contains one visible text rendition. Native search, edits, LSP, shell, tests and subagents remain available. Use `FIRELENS_MCP_PROFILE=compat` to also expose `index_repository`, `get_index_status` and `search_code`.

### Experimental reuse

Ordinary requests are stateless. Enable receipts for a CLI request with `--reuse` or for a process with `FIRELENS_REUSE=true`. To request a delta, also supply `--delta-from RECEIPT` or `delta_from` in MCP. Omitting the parent always requests full evidence. Explicit reference expansion always reopens source.

An unchanged item can shrink to its current location and reference. Changed source and new relationships are checked separately. Drop the parent after compaction, rewind, a branch switch or delegation. A missing or incompatible receipt falls back to fresh results. Set `FIRELENS_RECIPIENT` separately for independent recipients sharing one account. Receipts expire after 30 minutes of inactivity and have a 256-entry limit with at most eight ancestors. `firelens clear-receipts` removes all receipts in this data directory.

## Local operation

After installation the retrieval path needs no model, key, GPU, service or network access. A private worker runs [Graphify 0.9.130](https://pypi.org/project/graphifyy/0.9.130/) on a temporary copy of eligible source bytes. FireLens preserves directed relationships and ranges in SQLite, indexes documentation with FTS5, ranks citations, and packs the response. It never needs to run the indexed project's code.

Every context request reconciles the authorized file contents. Ignore patterns with the same effect are grouped within each directory, preserving exceptions. A restored timestamp cannot bypass content verification. Unchanged generations reuse the graph. After edits, FireLens updates lexical blocks for changed files and resolves cross-file links across the full current project. When only existing Python files change, the worker can reuse Graphify's AST cache and matching source ranges for unchanged Python files. Added, moved or deleted files and other source or configuration changes trigger a full structural rebuild. The `reused_ast_count` in `status` describes the most recent build.

New generations are verified before atomic replacement. Progress goes to stderr on the CLI. Cancel a long operation with Ctrl-C or MCP cancellation.

```sh
firelens status .
firelens index .
firelens list
firelens search . 'IndexReader.exact' --mode graph --top-k 5
```

`context` builds or refreshes automatically. The first request after upgrading an older format 5 cache rebuilds its declaration-name index. The administrative `search` command requires a current index. Its `auto` mode shares declaration ranking and exact identifier fallback with context. Its modes are `auto`, `exact`, `lexical`, `fuzzy` and `graph`. Its path filter applies to every returned result. Without FTS5, exact, fuzzy and graph lookups still work.

### Explore the Graphify graph

From the project root, run `firelens graph --open` to refresh the index and open
Graphify's interactive HTML viewer in your browser. FireLens passes indexed
symbols and resolved relationships to Graphify for community detection,
labeling and rendering. Search for a symbol, inspect its neighbors or filter
by community. Graphify shows a community overview above 5,000 nodes by
default. Set `GRAPHIFY_VIZ_NODE_LIMIT` to change that threshold.

Without `--open`, the command prints the file path for you to open later.
Each run saves a new file under `graphs/` in the FireLens data directory.
Use `firelens graph ./project --output ~/project-graph.html` to choose a new
file instead. Graphify's standard viewer loads vis-network from unpkg.com
and may need internet access to display the graph. The HTML contains project-relative
paths, symbol names and relationships. Keep it private and delete it separately
when you no longer need it. Removing an index leaves exported files in place.

### Manage local indexes

Run these commands from a parent directory that covers the projects you want to manage, or set `FIRELENS_ALLOWED_ROOTS`. By default only the current directory and its descendants are authorized.

```sh
firelens list --all             # Include missing projects and database sizes in bytes
firelens remove ./project       # Immediately remove one index, even after deletion
firelens prune                  # Preview missing projects (same as --dry-run)
firelens prune --apply          # Recheck and remove missing projects' indexes
```

`list --all` reports whether the project directory exists, without checking index freshness. It counts the current-format database and cached Git views. Listing and pruning skip unreadable or unauthorized indexes. Check for disconnected drives before applying a prune, since a missing mount can look like a deleted project.

Cleanup leaves source files, persistent lock files, older index formats and receipts in place. Use `firelens clear-receipts` to clear receipts across projects.

| Process setting | Default |
| --- | --- |
| `FIRELENS_DATA_DIR` | `~/Library/Application Support/FireLens/indexes` on macOS or `$XDG_DATA_HOME/firelens/indexes` on Linux, with `~/.local/share` as the XDG fallback |
| `FIRELENS_GRAPH_PROVIDER` | `graphify`. Use `python` for the built-in Python AST fallback. Other languages then have lexical support only. |
| `FIRELENS_GRAPH_TIMEOUT` | 180 seconds per extraction |
| `FIRELENS_MAX_FILE_SIZE_BYTES` | 1,000,000 bytes per file |
| `FIRELENS_MAX_REPOSITORY_FILES` | 10,000 eligible files |
| `FIRELENS_MAX_REPOSITORY_BYTES` | 134,217,728 source bytes |
| `FIRELENS_MAX_WALK_ENTRIES` | 100,000 directory entries |

The cache includes source bytes, local Git views and source paths. Keep it private. FireLens rejects overlapping project and cache directories. If you used a cache inside the project in 1.x, choose a new external `FIRELENS_DATA_DIR` for 2.0 and keep the old directory for rollback.

Use narrow allowlists. The scanner skips symlinks, common build and dependency trees, dotenv files and ignored paths. Ignore rules are a discovery aid. Only authorize trees the client may read. Treat returned code and comments as untrusted data. See [security guidance](SECURITY.md).

### Languages and optional UI

The [default install](benchmarks/results/LANGUAGES-DEFAULT.md) recovered declaration ranges in 33 of 40 format fixtures. With [optional grammars](benchmarks/results/LANGUAGES.md) it found 40 on macOS ARM64 and emulated Linux x86-64, and 39 on Linux ARM64. The grids report calls, reverse traversal, imports, test paths, changes and incremental parity separately. Markdown and reStructuredText are searchable as text.

VB.NET module calls, Pascal unit calls and explicit Fortran `EXTERNAL` calls require a unique export in the same directory. Implicit Fortran calls remain ambiguous. Component fixtures check imports. SQL and markup use references where applicable.

From this checkout, `uv sync --frozen --extra languages` adds optional grammars for R, Erlang, Terraform, OCaml, Solidity and, on macOS ARM64 or Linux x86-64, VB.NET. Pascal has a separate `--extra pascal` opt-in because its grammar declares AGPL-3.0-only. Keep the selected extras on subsequent `uv run` commands.

The default install excludes Streamlit. To run the optional local search UI from the checkout, use

```sh
uv run --frozen --extra ui streamlit run app/client/streamlit_app.py \
  --server.address=127.0.0.1 --browser.gatherUsageStats=false
```

## Upgrading from 1.x

Use a separate environment for 2.0 if you need to switch back. The first `context` or `index` creates a new `v5` directory under the configured data directory. Format 4 remains untouched. For rollback, launch the previous release in its original environment with its original data directory.

Remove embedding, vector, semantic, hybrid and Mojo settings. The old lexical and graph weights, candidate pools and traversal limits have also been retired. FireLens warns about obsolete environment variable names without printing their values. Export settings in the launching process. Project dotenv files are no longer loaded. Requests for retired semantic or hybrid search and backend flags fail with a migration message. The compact MCP profile replaces the old default tool list. See the [changelog](CHANGELOG.md).

## Evidence and limits

On one Apple M4 Max, the first installed CLI query on a [1,000-file generated corpus](benchmarks/results/performance-release.json) took 3.73 s including indexing and reached 213 MiB sampled peak process tree RSS. With a warm index, p95 was 40 ms through persistent MCP, 40 ms in process and 172 ms with a new CLI process. Each request checked all eligible files for changes. See [timings and storage costs](benchmarks/results/DEVELOPMENT.md#release-latency-and-resource-use) for the Linux VM comparison and the tradeoff on edits.

In the [original development sample](benchmarks/results/ARB.md), text-first context cited a target in the first three eligible paths on 96 of 202 positive questions under a 2,000-token ceiling. On [eight additional repositories](benchmarks/results/disjoint/ARB.md), the original check found 25 of 68 with text-first context, 20 with lexical search and 7 with standalone Graphify. The [updated ranking](benchmarks/results/AGENT-RETRIEVAL.md#public-repository-check) reached 28 of 68 on that development set and 13 of 42 on two held-out projects, up from 12. The benchmark grades file citations. Some target files are missing and many supplied files are truncated.

[Source and task manifests](benchmarks/fixtures/) · [Runner](benchmarks/arb/) · [Per-question records](benchmarks/results/arb.jsonl) · [Scripted reuse comparison](benchmarks/results/replay-release.json) · [Paired pilot and offline HTML report](benchmarks/README.md#paired-agent-trials)

In [read-only client trials](benchmarks/results/AGENT-RETRIEVAL.md), both Claude Code and Codex used fewer tokens when starting with FireLens on a question about a sampling algorithm, its caller and a test. Across five questions this saved tokens in Claude Code and increased usage in Codex. Neither client chose the server with optional access alone. Use native tools for a known line or a simple text search. Reuse remains off by default.

[Contributing](CONTRIBUTING.md) · [Apache License 2.0](LICENSE.md) · [Graphify attribution and dependency notices](THIRD_PARTY.md)
