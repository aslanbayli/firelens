# FireLens Agent Instructions

Keep code simple and readable over concise and complex. Prefer explicit names,
straightforward control flow, and small functions. Do not use clever
abstractions unless they remove real repeated complexity.

Use as few external dependencies as possible. Prefer the Python standard
library when it is sufficient. Add a dependency only when it clearly improves
correctness, performance, or maintainability.

Keep storage behind repository or store classes. Search and indexing
orchestration code must not contain raw SQL.

## Local retrieval

Keep CLI and MCP behavior in the shared runtime. Only pass authorized snapshot
bytes to the pinned Graphify worker. Preserve source locations, relationship
direction and uncertainty when changing the adapter. Keep index data outside
the source tree. Never run code from a repository being inspected.

Use a temporary data directory and temporary repositories for tests. Run
`uv run --frozen python -m unittest discover -s tests -v` for the default runtime
and repeat with `--extra languages --extra pascal` for the full grammar set.
Use the fixtures under `benchmarks/` to check changes to structural retrieval.

## Important rules

Never commit docs/ directory

Always create a new branch when working on a new feature and make commits with proper title and description for each implemented significant step
