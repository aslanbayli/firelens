<p align="center">
  <img src="assets/firelens.svg" width="320" alt="FireLens">
</p>

<p align="center">
  <strong>Local code search for coding agents.</strong><br>
  Trace callers, find related tests, and review Git changes within a token budget.
</p>

<p align="center">
  <a href="https://github.com/aslanbayli/firelens/tags"><img src="https://img.shields.io/github/v/tag/aslanbayli/firelens?label=version&amp;color=d95b1c" alt="Latest version"></a>
  <a href="https://github.com/aslanbayli/firelens/actions/workflows/tests.yml"><img src="https://github.com/aslanbayli/firelens/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests on main"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.14-3776ab?logo=python&amp;logoColor=white" alt="Python 3.14"></a>
  <a href="LICENSE.md"><img src="https://img.shields.io/badge/license-Apache_2.0-59636e" alt="Apache 2.0"></a>
</p>

<p align="center">
  <a href="#installation">Installation</a> &nbsp;·&nbsp;
  <a href="#choose-an-anchor">Usage</a> &nbsp;·&nbsp;
  <a href="#project-client-setup">Integrations</a> &nbsp;·&nbsp;
  <a href="#local-operation">How it works</a> &nbsp;·&nbsp;
  <a href="#evidence-and-limits">Benchmarks</a>
</p>

[![A SQLite change, its caller, and a test that never names the changed method](benchmarks/media/migration.gif)](benchmarks/media/migration.cast)

A change to `_ensure_column` leads through `initialize` to a migration test that never names the changed method. [Replay the demo](benchmarks/demo.py) against the [FireLens 1.0.0 source tree](https://github.com/aslanbayli/firelens/tree/7a8b1dbceffb334048be85f92c2359bd67693079).

<p align="center">
  <a href="#project-client-setup"><img src="assets/clients/codex-color.svg" width="18" align="absmiddle" alt=""> Codex</a> &nbsp;
  <a href="#project-client-setup"><img src="assets/clients/claude-color.svg" width="18" align="absmiddle" alt=""> Claude Code</a> &nbsp;
  <a href="#project-client-setup"><img src="assets/clients/gemini-color.svg" width="18" align="absmiddle" alt=""> Gemini CLI</a> &nbsp;
  <a href="#project-client-setup"><img src="assets/clients/cursor.svg" width="18" align="absmiddle" alt=""> Cursor</a> &nbsp;
  <a href="#project-client-setup"><img src="assets/clients/opencode.svg" width="18" align="absmiddle" alt=""> OpenCode</a> &nbsp;
  <a href="#project-client-setup"><img src="assets/clients/pi.svg" width="18" align="absmiddle" alt=""> Pi</a>
</p>

## Installation

FireLens 2.0 requires Python 3.14 on macOS or Linux. From the repository root, install with [uv](https://docs.astral.sh/uv/) and try a lookup on FireLens itself.

```sh
uv tool install --python 3.14 .
firelens context --symbol SQLiteIndexStore.promote --task refactor --budget 800
```

The first context request creates a local index. Look for the call from `index_to_sqlite` and the test path through `GenerationTests.build`. Follow a printed reference with `firelens context --ref HANDLE --detail implementation`. For a narrower follow-up, use `firelens context --ref HANDLE --expand test_assertions` on a test result. A static test path suggests what to check. Run the tests to verify behavior.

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
- `partial` can mean reduced detail, a parser warning, missing requested relationships or more results. Match confidence is independent. An `ok` response can contain inferred links or candidates. Traversal stops after two test hops, 20 distinct neighbors per node across requested directions and 100 expanded nodes. A missing edge says little about dynamic dispatch.
- `no_match`, `unsupported` or `unavailable` are cues to try a narrower identifier, native search or a direct read. For a trace beyond the indexed source, try `--query` with distinctive identifiers. If a handle is `stale`, repeat the original lookup.

Choose `--detail location`, `signature`, `outline`, `excerpt` or `implementation`. With `understand`, `auto` prefers complete declarations of up to 32 lines. Supporting excerpts can include uses of a call result, a possible field assignment, test inputs and assertions. These lines may be nonconsecutive. Follow the printed numbers or the JSON `lines` array. A test path is a static suggestion. A candidate field assignment is a text match.

On a line lookup, automatic detail includes the surrounding condition when space permits. The `debug` preset can show the whole enclosing function and the arguments passed by its caller. Asking for callers or tests in `locate` also shows the relevant source lines. Equally distant tests are drawn from different files in turn. Use explicit `include` groups for more neighbors, or reopen a single `ref` with `detail=implementation` for its full source. A large exact hit retains its location and reference. If the path itself exceeds the budget, `overflow` returns the handle so you can increase the budget.

The default budget is 1,600 estimated tokens. Valid budgets range from 128 to 8,192. FireLens measures the entire rendered text or CLI JSON, including the final newline, using UTF-8 bytes divided by three and rounded up. It enforces an independent 64 KiB ceiling. Actual tokenizer counts can differ. Client wrappers, model input and tool schemas are outside this budget.

Use `--json` for scripting. Each item includes `group`, `detail` and `ref`. JSON preserves fully qualified names when the text view shortens repeated directory prefixes. Batches return `results` and `budget_each`. Copy a returned `cursor` into the **same** request to continue. A reference starts a new request. For a long implementation, repeat the reference request with its cursor to page through the body. After a snapshot change, restart pagination.

### Fill a gap without rereading the file

Cite the numbered lines directly when they establish the answer. A `complete` label (`source_complete: true` in JSON) means the item includes every source line in the declaration. It says nothing about runtime behavior or the certainty of a link. Within a response, `see above` (`shared`) means an earlier item supplied some or all of those lines. Gaps in a numbered excerpt remain gaps. Check uncertain links against the relevant source.

Use the **reference on the item you want to inspect**. A caller reference remembers the call site. A line-specific reference expires if that file changes. Supply `ref` and `expand` in MCP or use the CLI. Omit `detail` and `include`.

```sh
firelens context --ref HANDLE --expand call_arguments
```

| Expansion | Evidence requested |
| --- | --- |
| `enclosing_condition` | A nearby guard or loop |
| `call_arguments` | The call, including a short multiline argument list |
| `return_value` | A return or yield expression |
| `error_handling` | A nearby error or exception handler |
| `test_assertions` | Checks on the result and a final expectation |
| `implementation` | The declaration body, paged if necessary |

The first five use bounded text patterns within the authorized declaration. They return candidates. A `no_match` here only means no recognizable expression was found in that window. Use the full implementation or a native read for the remaining uncertainty.

### Inspect Git changes

`--diff staged` compares local HEAD with raw index blobs. `--diff worktree` compares HEAD with the tracked working tree, including staged and unstaged changes. Add `--untracked` only when you want nonignored new files. A new repository starts from an empty baseline. Run from the worktree root.

Deleted declarations and their callers carry a `HEAD` label. Expanding a review reference rechecks the original Git view. A unique unchanged file move can be shown as a rename. Other moves may appear as an addition and a deletion. Binary, oversized, unsupported and unparseable inputs can limit the review. Git history is optional for ordinary lookups.

## Project client setup

From the project root, preview the integration you want. Add `--apply` to write it. Plain installation registers MCP, except on Pi where it installs a CLI skill. **Automatic routing is opt-in**. Use `--mode auto` for the normal registration plus a local hook, extension or rule.

```sh
firelens client install codex --mode auto
firelens client install codex --mode auto --apply
firelens client uninstall codex --mode auto
firelens client uninstall codex --mode auto --apply
```

Replace `codex` with the desired client. The preview shows only the inserted or removed fragments. Repeating a matching install leaves files unchanged. Auto removal retains a matching registration installed separately. Edited, unsafe or conflicting entries can prevent a change. Resolve the conflict and preview again. Review any machine-specific absolute paths before sharing project files.

| Client name | Default destination | What auto adds |
| --- | --- | --- |
| `codex` | `.codex/config.toml` | `UserPromptSubmit` in `.codex/hooks.json` |
| `claude` | `.mcp.json` | `UserPromptSubmit` in `.claude/settings.json` |
| `gemini` | `.gemini/settings.json` | `BeforeAgent` in the same file |
| `pi` | `.pi/skills/firelens/SKILL.md` | `before_agent_start` in `.pi/extensions/firelens.ts` |
| `opencode` | `opencode.json` or an existing `opencode.jsonc` | v1 and v2 prompt adapters in `.opencode/plugins/firelens.ts` |
| `cursor` | `.cursor/mcp.json` | A static, always-applied `.cursor/rules/firelens.mdc` rule. The [prompt hook](https://cursor.com/docs/hooks) validates submission and has no field for adding context. |

- **Trust.** Review the command and approve the project, MCP server and hook or extension in the client as needed. Codex can skip unapproved hooks. Claude Code may defer tool discovery. Gemini headless sessions can require an explicit policy allowing `firelens_context`. FireLens leaves these decisions to the client. Restart or reopen the project if necessary.
- **Pi.** For a release with native MCP support, also run `firelens client install pi --mode mcp --apply` to register a direct tool in `.pi/mcp.json`. Use `--mode mcp` again to remove it. The skill remains usable with earlier versions.
- **OpenCode.** The installer preserves v1's `mcp.firelens` layout or detects an existing v2 `mcp.servers` map. For a new v2 project, start with `{"mcp":{"servers":{}}}` in `opencode.json` before installation. New v2 entries disable Code Mode for direct tool visibility. The installer never launches a project binary to infer a version.
- **Other modes.** `--mode skill` adds a CLI skill. Keep `firelens` on PATH. `--mode guidance` adds static instructions to `CLAUDE.md` or `AGENTS.md` for Claude Code or Codex. To use a separate MCP installation, pass `--executable /absolute/path/to/firelens-mcp`. Auto hooks use its sibling `firelens`. Use the same mode and executable for removal.

### How automatic routing works

The local router reads a prompt and recommends a first lookup. It stays silent for simple file reads, exact occurrences, explicit native-tool preferences and unclear tasks. Callers, tests and implementation questions can prompt a FireLens lookup. A trace or impact question can use both MCP and native evidence. The agent keeps control of its tools. A recommendation can be ignored. See the [measured adoption and read overlap](benchmarks/results/HARNESS-ROUTING.md).

For another harness, start with the portable stdin interface.

```sh
printf '%s\n' '{"prompt":"Who calls send_email()?","capabilities":{"mcp":true}}' | firelens route --json
```

```json
{"route":"firelens","intent":"callers","confidence":"high","strategy":{"task":"locate","budget":1600,"include":["definition","callers"]}}
```

`route` can be `native`, `firelens`, `hybrid` or `defer`. When a strategy is present, supply one anchor from the request. An adapter can pass booleans for `capabilities.mcp`, `capabilities.cli`, `capabilities.context_injection` and the top-level `index_available`. With an absolute `cwd`, the router can check for the cache file. This only estimates startup cost. It defers weaker requests on a known cold index. Retrieval always verifies current source.

Use `--client NAME` for a client-specific response. Hooks receive a fixed hint or an empty object. Extensions receive plain text or empty output. The router accepts at most 256 KiB of JSON and 16,384 prompt characters. Invalid hook input produces no guidance. Invalid portable input returns exit code 2. Routing never stores the prompt, echoes it into privileged context, builds an index or calls a provider. A harness still applies its usual data-handling rules.

To add a client, map its project files and capabilities in the [registry](app/interfaces/harnesses.py). Reuse the [policy](app/core/routing.py). A client that accepts the existing event format can share a command hook. For another protocol, translate its prompt and response at the adapter boundary. Keep both a structural question and a silent local read in the [client checks](benchmarks/README.md#read-only-client-trials).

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

An unchanged item can shrink to its current location and reference. Overlapping windows return only missing whole lines when the receipt, content and relationship still match. Look for `new lines` (`delta: true`). Sparse excerpts never cover unseen gaps, and partial lines are ineligible. Receipts store fingerprints and offsets without prompts or source text. Changed source and new relationships are checked separately. Drop the parent after compaction, rewind, a branch switch or delegation. A missing or incompatible receipt falls back to fresh results. Set `FIRELENS_RECIPIENT` separately for independent recipients sharing one account. Receipts expire after 30 minutes of inactivity and have a 256-entry limit with at most eight ancestors. `firelens clear-receipts` removes all receipts in this data directory.

## Local operation

![Graphify extracts symbols and relationships from eligible files. FireLens indexes them in SQLite and returns cited source through the CLI or MCP.](assets/retrieval.svg)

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

In [earlier trials](benchmarks/results/AGENT-RETRIEVAL.md), neither Claude Code nor Codex chose FireLens with optional access alone. With [automatic routing](benchmarks/results/HARNESS-ROUTING.md), both used MCP first for all 12 implementation, caller and test questions and stayed native on all eight controls. On the sampling question, Claude Code used 47.5% fewer total tokens and Codex used 32.1% fewer. Across all five questions Claude Code used 20.3% fewer and Codex used 4.0% more. Two repeats per question are too few to predict a general saving. Routing and cross-request reuse remain opt-in.

[Contributing](CONTRIBUTING.md) · [Apache License 2.0](LICENSE.md) · [Graphify attribution and dependency notices](THIRD_PARTY.md)
