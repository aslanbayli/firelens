# Changelog

All notable changes to FireLens are documented here. The project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- Context separates missing evidence from match confidence. Numbered items
  report source completeness and lines shared with earlier items. Clients
  should check inference and candidate labels even when the status is `ok`.
- Call and test excerpts preserve multiline arguments, later uses, setup and
  final assertions. Debug lookups can include a complete enclosing function
  and caller inputs. Equally distant tests rotate across files.
- Explicit receipt deltas can reuse overlapping whole lines from earlier
  windows. Gaps, partial lines and changed content remain eligible for display.
- Multiword queries rank declaration names and matching source lines before
  applying file diversity. Clear name matches can now surface callers and tests.
  Existing format 5 indexes refresh once to add the declaration-name index.
  A missing declaration table or capability marker also triggers a rebuild.
- Keyword lists preserve compound names and spread matches across files.
  Competing identifiers stay separate. A filename-only result is labeled
  `path match` and does not imply a relationship.
- `understand` favors short implementations and numbered evidence from a
  caller and test. Ask for `imports` explicitly on a function. File outlines
  retain their import context. Automatic trace lookups include the cited line.
- The text view shortens redundant name prefixes and numbers implementation
  and excerpt lines. JSON clients should use `lines` for nonconsecutive excerpts.
  A page ending immediately after a newline cites only the lines it contains.
- Freshness scans group like ignore patterns while retaining full content
  checks, nested rule order and symlink protections.
- FireLens is now distributed under the [Apache License 2.0](LICENSE.md).

### Breaking changes for 2.0

- Rebuild the local cache with `firelens index .` or a context request. Format 5 uses a separate
  subdirectory and leaves the version 1 database available for rollback.
- Semantic search, both hybrid modes, embedding metadata, backend selection
  and the Mojo build have been removed. Use exact, lexical, fuzzy, graph or
  automatic search. Remove the old model and backend environment variables.
- Export configuration in the launching process. Project dotenv files are
  no longer loaded. Streamlit is available through the optional `ui` extra.
- The compact MCP profile exposes one tool, `firelens_context`. Set
  `FIRELENS_MCP_PROFILE=compat` to add the indexing, status and search tools.
  Existing integrations should review the revised search modes and response fields.

### Added

- `firelens route --json` recommends a lookup from a prompt on stdin.
  `firelens client install NAME --mode auto` previews project routing via
  Claude Code, Codex and Gemini CLI hooks, Pi and OpenCode extensions, or
  a static Cursor rule. Only `--apply` changes project files.
- Gemini CLI and Pi can register MCP directly. Pi keeps its default CLI skill.
  OpenCode setup also recognizes the nested v2 server map.
- `ref` plus `expand` requests a condition, arguments, return, error handler,
  assertion or implementation in the CLI and MCP. Line-specific references
  retain their call site and expire when the source file changes.
- [Harness checks and paired runs](benchmarks/results/HARNESS-ROUTING.md)
  measure automatic selection, repeated source lines and native reads after MCP.
- `firelens client install codex --mode guidance` and the equivalent `claude`
  command preview project instructions for choosing between native tools and
  MCP. Installing or removing the block requires `--apply`.
- `--literal` and MCP `literal` return exact matching lines, including multiple
  sites in a declaration. Unresolved code-shaped identifiers use the same
  fallback. Graph references and text occurrences remain distinct.
- `--queries` and MCP `queries` resolve two to five questions with one verified
  snapshot and a shared budget. Each result can be continued separately.
- [Regression cases and opt-in client trials](benchmarks/README.md#read-only-client-trials)
  check visible evidence, response size and agent usage in Claude Code and Codex.
- Graphify 0.9.130 supplies local structural extraction. Indexing requires
  no model downloads, API key or network service. See the feature grids for
  the [default install](benchmarks/results/LANGUAGES-DEFAULT.md) and
  [optional grammars](benchmarks/results/LANGUAGES.md).
- Python edits can reuse unchanged files' ASTs while resolving calls again.
  Static test suggestions recognize JUnit annotations, Rust test attributes
  and literal JavaScript and TypeScript test callbacks with named imports.
- `firelens context` and MCP share seven task presets, budgeted citations,
  caller and test paths, ambiguity handling and explicit source expansion.
- Review tracked worktree or staged changes against local HEAD. Deleted
  declarations and their callers retain the source view they came from.
- Optional, expiring receipts support explicit deltas. Reuse defaults to off.
- [Offline checks and paired evaluation tools](benchmarks/README.md)
  cover installation, public source subsets and provider usage accounting.

### Fixed

- Large exact hits keep a location or reference even when source will not fit.
- Changed and removed definitions lose their old edges on refresh. Type-bound
  callers and indirect test suggestions include their source and confidence.

## [1.0.0] - 2026-08-16

FireLens 1.0.0 is the first stable open-source release.

### Added

- Local STDIO MCP tools for repository indexing, freshness checks, and bounded
  code search.
- Exact, fuzzy, lexical, semantic, hybrid RRF, normalized weighted, and
  graph-aware retrieval modes.
- Incremental and atomic SQLite indexing for Python source, Markdown, and
  reStructuredText documentation.
- Statically derived calls, imports, inheritance, references, file dependency,
  and test-to-implementation graph edges.
- JSON CLI and Streamlit interfaces over the same application runtime.
- Optional Mojo acceleration for fuzzy scoring and large semantic rankings.
- Repository allowlists, bounded snippets, cooperative MCP cancellation, and
  cross-process index locking.
- Contribution, security, conduct, issue, pull request, and CI guidance for the
  open-source community.

[Unreleased]: https://github.com/aslanbayli/firelens/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/aslanbayli/firelens/releases/tag/v1.0.0
