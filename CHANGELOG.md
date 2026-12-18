# Changelog

All notable changes to FireLens are documented here. The project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Breaking changes for 2.0

- Rebuild the local cache with `firelens index .`. Format 5 uses a separate
  subdirectory and leaves the version 1 database available for rollback.
- Semantic search, both hybrid modes, embedding metadata, backend selection
  and the Mojo build have been removed. Use exact, lexical, fuzzy, graph or
  automatic search. Remove the old model and backend environment variables.
- Export configuration in the launching process. Project dotenv files are
  no longer loaded. Streamlit is available through the optional ui extra.
- Graphify 0.9.130 supplies local structural extraction. Indexing requires
  no model downloads, API key or network service.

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
