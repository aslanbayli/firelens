# Reproducing the FireLens checks

[Development record](results/DEVELOPMENT.md) · [Graph comparison](results/PROVIDER.md) · [Language checks](results/LANGUAGES.md) · [Fixed-budget results](results/ARB.md) · [Paired agent trials](#paired-agent-trials)

Start at the root of a trusted Git checkout. Use Python 3.14, Git and uv. Keep data, environments, reports and public downloads in a new directory outside the checkout. The examples share the following shell variables.

```sh
src=$PWD
run=$(mktemp -d)
export UV_NO_ENV_FILE=1
export UV_PROJECT_ENVIRONMENT="$run/env"
uv lock --check
uv sync --frozen
py="$run/env/bin/python"
```

Use a clean shell without existing `FIRELENS_*` settings. Fetch dependencies and public inputs before disconnecting. The offline checks run without an API key. The opt-in live client trials require authenticated clients and use provider quotas. The `--offline` flag controls uv's own network access. To deny networking to an entire test process on macOS, prefix the executable with `sandbox-exec -p '(version 1)(allow default)(deny network*)'`. On Linux, use an isolated container with `--network none` and preinstalled dependencies. The performance observer has its own macOS sandbox option.

## Local contract and timing

The [measured results](results/DEVELOPMENT.md#release-latency-and-resource-use) include [macOS](results/performance-release.json), a [constrained Linux ARM64 VM](results/performance-linux-arm64.json) and a [paired edit comparison](results/refresh-comparison.json). Use the same corpus digest and distinguish new process startup from repeated service calls.

```sh
"$py" -m unittest discover -s tests -v
"$py" -m benchmarks.fixtures.materialize python "$run/example"
(
  cd "$run/example"
  FIRELENS_DATA_DIR="$run/example-index" "$run/env/bin/firelens" context \
    --symbol pricing.discount --task refactor \
    --include definition,callers,tests --budget 800
)
"$py" -m benchmarks.performance --samples 40 --output "$run/performance.json"
```

[The cases](fixtures/cases.json) provide four initial source trees and 15 scenarios. The materializer also accepts `receiver`, `typescript` and `large`. Tests create local Git histories, mutate files and send requests over the real CLI and MCP stdio transports. They cover access boundaries, stale expansions, rollback, cancellation, optional receipts and parser failures.

The [timing runner](performance.py) generates 1,000 Python files by default. Add `--mixed` for 750 Python files, 200 TypeScript files and 50 documents. This tree also has 100 ignored files, 152 root ignore patterns and 50 nested ignore files with exceptions. It measures import and runtime setup, initial indexing, unchanged and edited refreshes, storage, and full in-process context latency. Each of 40 measured requests follows three initial warmups and includes a content scan. The report breaks out scan time. The outer process samples aggregate RSS roughly every 50 ms using macOS `ps` or Linux procfs. Shared pages may count twice and brief peaks may be missed.

Add `--deny-network` on macOS to sandbox the measured processes while leaving the observer able to sample memory. Add `--firelens "$run/installed/bin/firelens"` after the packaging step for a first-use measurement with a fresh CLI process, home and index. The runner then measures new CLI processes and persistent MCP round trips on the same warm index. Both transports must return identical evidence. MCP initialization is timed separately. Keep CPU, memory limits, platform, sample count, package versions and corpus digest with the report.

On Linux, enforce isolation externally with `--network none`. The observer checks the kernel interface flags before and after timing. The `network_disabled` observation requires loopback to be the only interface up at both checks. Docker can expose inactive tunnel interfaces and metadata in `/sys/class/net`. These checks help detect a misconfigured run. They cannot enforce isolation.

## Historical and upstream controls

The [incremental parity tests](../tests/test_incremental_parity.py) compare Python edits with clean extraction, including an invalid declaration, changed imports and renamed targets. The worker can restore Graphify's portable Python AST entries and matching source ranges when only existing Python files changed. The private SQLite generation stores compressed entries with checksums tied to each path and source digest. The uncompressed limits are 512 KiB per entry and 16 MiB per generation. Any miss falls back to parsing that file. Cross-file resolution sees every current input on every rebuild. The timing report includes the number of AST hits on a one-file edit.

The original version requires its own environment. It has a much larger dependency set, including ML packages. The [control script](baseline_v4.py) uses the original fake embedder for indexing. It never downloads or runs a model. The historical suite and control should run only on the trusted reference archive.

```sh
mkdir "$run/v4"
git archive 7a8b1dbceffb334048be85f92c2359bd67693079 | tar -xf - -C "$run/v4"
oldpy="$run/v4-env/bin/python"
(
  cd "$run/v4"
  export UV_PROJECT_ENVIRONMENT="$run/v4-env"
  uv sync --frozen --no-install-project
  export HF_HUB_OFFLINE=1
  "$oldpy" -m unittest discover -s tests -v
  "$oldpy" "$src/benchmarks/baseline_v4.py" > "$run/v4.json"
)
"$py" -m benchmarks.compare_graphs --control "$run/v4" > "$run/providers.json"
```

[Baseline observations](results/BASELINE.md) include the historical 80-test probe. If you have its external `pairs.csv`, run `"$py" -m benchmarks.observations /absolute/path/to/pairs.csv`. The reader imports neither codebase.

The [Graphify control](compare_graphs.py) compares extraction, directed assembly, upstream CLI output and FireLens normalization on identical files. Run in a disposable environment with no client credentials. [The initial package selection](graphify-control.txt) records the narrower M1 environment. Current checks use the locked project dependencies. Preserve both successes and unresolved calls when upgrading the provider.

## Language matrix

Compare the [default grid](results/LANGUAGES-DEFAULT.md) with the [extended grid](results/LANGUAGES.md) on macOS. The [platform comparison](results/DEVELOPMENT.md#language-coverage-by-installation) links to the Linux runs and explains the VB.NET exception.

```sh
"$py" -m benchmarks.public_examples "$run/public" --fetch
uv sync --frozen
"$py" -m benchmarks.language_matrix --public-cache "$run/public" --output "$run/matrix-default"
uv sync --frozen --extra languages --extra pascal
"$py" -m unittest discover -s tests -v
"$py" -m benchmarks.language_matrix --public-cache "$run/public" --output "$run/matrix"
uv sync --frozen --extra ui
"$py" -m unittest discover -s tests -p ui_smoke.py -v
uv sync --frozen
```

The fetch command verifies each file against the Git blob ID in [the public source manifest](fixtures/public.json). Reuse an existing cache without `--fetch`. Omitting `--public-cache` runs the local examples alone. The optional Pascal grammar declares AGPL-3.0-only. See [dependency notices](../THIRD_PARTY.md). VB.NET is enabled on macOS ARM64 and Linux x86-64 where wheels are available.

[Fixtures](fixtures/languages.py) specify expected source lines independently of the parser. The matrix reports each capability separately, with shadowing, deletion, invalid bytes, syntax errors in valid UTF-8, CRLF, diff and clean-build parity checks. The public smoke test counts returned ranges. It never executes the fetched code.

## Payload diagnostics

The following checks use Node, npm and a benchmark-only offline tokenizer. Install it outside the source tree. Keep the same tokenizer and response ceiling for all compared methods.

```sh
mkdir "$run/meter"
cp benchmarks/tokenizer/package*.json "$run/meter/"
npm ci --prefix "$run/meter" --ignore-scripts --no-audit --no-fund
"$py" -m benchmarks.diagnostics --meter "$run/meter" --arms ABCG \
  --repeats 3 --output "$run/replay.json"
"$py" -m benchmarks.diagnostics --meter "$run/meter" --arms CD \
  --repeats 3 --output "$run/reuse.json"
"$py" -m benchmarks.diagnostics --meter "$run/meter" --arms ABCDG \
  --repeats 3 --output "$run/replay-release.json"
```

[The forced replay](diagnostics.py) exercises fixed literal searches or native diffs, direct definitions and callers, task presets, opt-in reuse and Graphify's code-only query path. All strategies use an 800-token output budget. The initial [pre-reuse report](results/replay.json) predates the seven-request long session in [the C/D run](results/reuse.json). The current runner includes that session for every arm. Random receipt strings and worktree-bound references make encoded counts vary slightly.

The counter measures visible payloads using `js-tiktoken` 1.0.21 and `o200k_base`. It also calibrates the vocabulary-free UTF-8 estimate. The `extra_mcp_discovery` field counts the compact tool list and server instructions separately after a real stdio handshake with each arm, before calling any tools. Arm A adds no server. Client wrappers and actual model exposure vary. The counts exclude the rest of the conversation, model output and decision costs. Only provider counters from actual trials support claims about total usage.

## Frozen public retrieval

[Agent Retrieval Bench](https://github.com/eyuansu62/agent-retrieval-bench/tree/9e4d68937f29d5967afd62f4f6a24c1478298133) provides [five public release subsets](https://huggingface.co/datasets/eyuansu71/agent_retrieval_bench/tree/5901e1ee3aff048290db72edf9c63bc498b79ea3). The first command downloads about a gigabyte and checks the archive digests in [the reader](arb/corpus.py). Run the second command offline, with the verified tokenizer and historical environment above.

```sh
"$py" -m benchmarks.arb --cache "$run/arb" --fetch
"$py" -m benchmarks.arb --cache "$run/arb" --meter "$run/meter" \
  --v4-archive "$run/v4" --v4-python "$oldpy" \
  --max-files 1000 --jobs 3 --output "$run/results"
"$py" -m benchmarks.arb.abstention --cache "$run/arb" --results "$run/results" \
  > "$run/results/abstention.json"
```

The runner streams base file records into temporary trees, keeps answers and future changes outside, and never runs project tests. To omit the historical Python comparison, omit both v4 options. Use `--families code2test` for a smaller run. A checkpoint resumes only with a matching revision and protocol. Start a new output directory for a different comparison.

Review the [manifest](results/arb-manifest.json), [per-question observations](results/arb.jsonl) and [grouped report](results/ARB.md). The file cutoff applies to the original release manifest. Every method gets the same eligible source snapshot and projected terms or allowed location. The scorer clips rendered text to 1,000, 2,000 or 4,000 actual tokens. It counts complete file citations, excludes supplied paths and retains missing targets in the denominator. Negative cases require an abstention. Many files are truncated prefixes. These labels cannot certify edge direction or precision. This development subset has been used to evaluate retrieval changes. Reserve separate repositories for any holdout.

The final command tests a possible filter against the recorded 2,000-token text results. For queries with at least three distinct terms, it looks for a whole snake_case or camelCase identifier or two whole query words in a single block, including its path. The [offline audit](results/abstention.json) reports how many weak responses the filter would suppress and how many good hits that would lose. The audit describes a historical filter. Current multiword discovery independently considers name, line and path evidence.

### Separate repository sample

Freeze the retrieval implementation at `6f4df29`. Before examining predictions for any additional projects, exclude every repository in the 1,000-file development sample, including its larger snapshots. Use all five release archives and a 3,000-file cutoff on the remaining projects. The primary comparison is text-first context against lexical search and standalone Graphify on positive hit@3 with a 2,000-token ceiling. Report negative abstentions and the full budget and task breakdowns even if performance decreases. Keep this check separate from the development numbers and any future agent trials.

```sh
"$py" -m benchmarks.arb --cache "$run/arb" --meter "$run/meter" \
  --v4-archive "$run/v4" --v4-python "$oldpy" \
  --disjoint-from benchmarks/results/arb-manifest.json \
  --max-files 3000 --jobs 3 --output "$run/disjoint"
```

The [separate report](results/disjoint/ARB.md), [source manifest](results/disjoint/arb-manifest.json), [individual results](results/disjoint/arb.jsonl) and [abstention audit](results/disjoint/abstention.json) use the runner at `f98f43f` with the same application code as `6f4df29`. The same source revisions can be rerun from a newer checkout as development checks. Reserve fresh repositories for any new independent comparison.

### Reproduce the retrieval update

The [retrieval comparison](results/AGENT-RETRIEVAL.md#public-repository-check) treats the 3,000-file sample as development data. For the new holdout, exclude every project in both historical manifests and allow up to 10,000 release files. Run the following in each trusted checkout, first at `8f18cce` and then at `ef579e3`, using the verified archives and tokenizer above. Use different output directories for each revision.

```sh
"$py" - "$run/excluded.json" <<'PY'
import json
import sys
from pathlib import Path

root = Path("benchmarks/results")
base = json.loads((root / "arb-manifest.json").read_text())
extra = json.loads((root / "disjoint/arb-manifest.json").read_text())
base["snapshots"].extend(extra["snapshots"])
Path(sys.argv[1]).write_text(json.dumps(base))
PY
revision=$(git rev-parse --short HEAD)
"$py" -m benchmarks.arb --cache "$run/arb" --meter "$run/meter" \
  --disjoint-from benchmarks/results/arb-manifest.json \
  --max-files 3000 --jobs 2 --output "$run/development-$revision"
"$py" -m benchmarks.arb --cache "$run/arb" --meter "$run/meter" \
  --disjoint-from "$run/excluded.json" \
  --max-files 10000 --jobs 2 --output "$run/holdout-$revision"
```

Filter each output `arb.jsonl` to `budget == 2000` and methods `context_text` and `literal`. Pair rows by `task`. We ran [those adapters](arb/adapters.py) directly and reused identical snapshots by digest. The full runner above also produces other budgets and controls. Opaque references can change token counts slightly. The [published rows](results/retrieval-coverage.jsonl) group both abstention subtypes together. Use `sample` and `task` as the joint key. A positive hit in the first three needs a value at most 3 in `ranks`. The `literal` control is a fixed line-ranking script, independent of the MCP `literal` parameter.

For the separate `sensitivity` rows, use only the ten Ruff tasks from the holdout. Keep the same projection and budgets. In a temporary copy of [the corpus reader](arb/corpus.py), omit only the final Python-only narrowing in `sources`. This retains other supported languages, including Rust, on both sides of the comparison. These repeated questions must stay out of the primary totals.

## Distribution and client checks

See [the installation and concurrent worktree results](results/DEVELOPMENT.md#m6-client-and-distribution-checks) for the measured revisions, artifact digests, dependency inventories, installation sizes, first requests and emulation limits. The [client inventory](results/clients.json) and [pilot transport report](results/pilot-transport.json) record the separate integration checks.

Build on a clean checkout. Prepare wheels for the matching Python, OS and architecture while online. The package verifier creates an empty tool home and cache for each install. It checks notices, both entry points, the first query, expansion, search, CLI/MCP equality, absence of project writes and uninstall.

```sh
uv build --out-dir "$run/dist"
uv export --frozen --no-emit-project --no-dev -o "$run/runtime.txt"
uv run --no-project --python 3.14 --with pip python -m pip download \
  --only-binary=:all: --require-hashes -r "$run/runtime.txt" -d "$run/wheels"
uv run --no-project --python 3.14 --with pip python -m pip download \
  --only-binary=:all: "setuptools>=77" wheel packaging -d "$run/wheels"
"$py" -m benchmarks.package_smoke --dist "$run/dist" \
  --wheelhouse "$run/wheels" --output "$run/install.json"
uv run --no-project --offline --python 3.14 --with pip python -m benchmarks.package_smoke \
  --installer pip --dist "$run/dist" --wheelhouse "$run/wheels" --output "$run/pip-install.json"
uv venv --python 3.14 "$run/installed"
uv pip install --offline --no-index --find-links "$run/wheels" \
  --python "$run/installed/bin/python" "$run/dist/"*.whl
```

The second check uses pip in fresh virtual environments. It can also run as `python -m benchmarks.package_smoke --installer pip` with the same arguments on a CPython 3.14 host that already has pip. Each installer must pass the same retrieval, notice and removal checks for the wheel, source distribution and extracted source directory.

For an offline rebuild with the prepared wheelhouse, fix the archive timestamp for the wheel and compare it with a separate build from the source distribution. The recorded run used setuptools 84.2.1, wheel 0.48.0 and packaging 26.4. Repeat the check in clean output directories.

```sh
export SOURCE_DATE_EPOCH=$(git log -1 --format=%ct -- app pyproject.toml README.md THIRD_PARTY.md notices LICENSE.md)
uv build --offline --no-index --find-links "$run/wheels" --out-dir "$run/build"
uv build --offline --no-index --find-links "$run/wheels" --wheel \
  "$run/build/"*.tar.gz --out-dir "$run/from-source"
cmp "$run/build/"*.whl "$run/from-source/"*.whl
```

Exercise [concurrent CLI requests](worktree_smoke.py) against two Git worktrees sharing a cache directory. The two copies start with identical code. The check exchanges references and receipts between the copies, edits only one of them and forces an explicit reread in each. Every transient `unavailable` response is counted and must contain no evidence. The check fails after four retries.

```sh
"$py" -m benchmarks.worktree_smoke --firelens "$run/installed/bin/firelens" \
  --workers 8 > "$run/worktrees.json"
```

With the public sample cache from the language matrix and the original Git revision available, verify the installed executables against the [pilot lookups](pilot_smoke.py).

```sh
"$py" -m benchmarks.pilot_smoke --public-cache "$run/public" \
  --firelens "$run/installed/bin/firelens" > "$run/pilot-transport.json"
```

This checks 15 fixed requests across 12 temporary worktrees, including second reads in new processes. It checks citations, a genuine negative, staged isolation, the output ceiling and byte-for-byte CLI and MCP text parity. The output contains only task identifiers and payload measurements. It does not grade an agent's ability to choose a request, make an edit or solve the tasks.

For [client discovery](clients.py), have the selected executables already on PATH and deny outbound network access externally. The script starts each local client with a disposable home, credential-free environment and synthetic project. It verifies preview, installation, repeat installation, discovery and removal. It never submits a prompt. Codex uses trust only for the temporary fixture. Claude Code retains its normal approval gate. Cursor's CLI approves the fixture server and lists its tools. The default set is Codex, Claude Code, Cursor (`cursor-agent`), Pi, OpenCode and Gemini CLI. Append `--clients codex pi` to limit the check to those two.

```sh
"$py" -m benchmarks.clients --bin-dir "$run/installed/bin" --output "$run/clients.json"
"$py" -m benchmarks.clients --bin-dir "$run/installed/bin" --auto --output "$run/clients-auto.json"
"$py" -m benchmarks.extensions --bin-dir "$run/installed/bin"
"$py" -m benchmarks.gemini --bin-dir "$run/installed/bin"
"$py" -m benchmarks.demo --firelens "$run/installed/bin/firelens" --output "$run/media"
```

The [extension](extensions.py) and [Gemini CLI](gemini.py) checks use actual clients and a scripted model on loopback. They check delivery of the hint, a real MCP call with a definition and caller, and a silent control with a native read. They need local sockets and no provider credentials. Run `benchmarks.extensions --clients opencode` with each desired OpenCode release first on PATH, keeping the same `--bin-dir`. These checks measure integration. An actual model can choose different tools.

The recording needs the historical Git commit locally. It shows a real SQLite helper change, a path to an indirect test and a source expansion. The default output is [an asciicast](media/migration.cast). To also regenerate [the GIF](media/migration.gif), install Pillow 12.3.0 in a separate benchmark environment and append `--font /absolute/path/to/a/monospace-font`. The recorded run used Menlo on macOS.

## Read-only client trials

[Automatic routing results](results/HARNESS-ROUTING.md) · [Earlier retrieval trials](results/AGENT-RETRIEVAL.md) · [Discovery regression](fixtures/discovery.py) · [Live runner](trials/live.py) · [Scoring](trials/live_report.py)

Run the offline checks first. Use the tokenizer setup in [Payload diagnostics](#payload-diagnostics). The discovery fixture exercises a real compact MCP server and scores source text visible on the first response, including a distant test assertion, a field default and absent identifiers. It exits with a failure if any required evidence disappears or excluded distractors return. Reference strings depend on the temporary root, so token counts can vary slightly.

```sh
"$py" -m benchmarks.discovery --tokenizer "$run/meter"
"$py" -m benchmarks.performance --mixed --samples 16 --output "$run/mixed.json"
```

For live trials, run from the FireLens checkout with Claude Code or Codex already authenticated. The default questions cover a migration test, a trace and a one-file control from the historical FireLens fixture. Provide a model available to each account. Omitting `--run` prints the randomized plan without starting the clients. **With `--run`, clients send prompts and selected source to their providers and consume account usage.** Use only sources you are authorized to share. Keep the new output directories private. They contain source excerpts, client events, answers, the plan and the grading criteria.

```sh
"$py" -m benchmarks.trials.live --client codex --model "$codex_model" \
  --auto --repeats 2 --seed 8131 --output "$run/codex" --run
"$py" -m benchmarks.trials.live --client claude --model "$claude_model" \
  --auto --repeats 2 --seed 8647 --output "$run/claude" --run
```

Use `--tasks /path/to/cases.json --snapshot /path/to/authorized/project` for a custom source. The JSON file is an array. A reference entry can use `{"id":"sqlite-column","source":"reference"}`. A custom entry needs a distinct `id`, `source` set to `snapshot`, one `question` and a private `oracle` with pass criteria. Only the question and common run instructions enter the prompt. The runner copies eligible source bytes into temporary trees, excluding common agent instructions and configuration. It verifies their source digests between attempts. Review inputs for sensitive material and use a trusted project. This copy step is not a secrets scanner or an operating system sandbox.

Each attempt starts a new read-only client process. The native and comparison arms receive the same prompt. Only the comparison arm has the compact MCP server. With `--auto` the client runs the generated prompt hook, with its output copied to a private file to distinguish a hint from a silent or missing hook. Omit `--auto` to test optional MCP alone. Add `--first` for a third arm explicitly requesting FireLens first. Native tools remain available. Claude Code has Grep, Glob, Read and ToolSearch. Codex runs with its read-only sandbox, user configuration disabled and subagents disabled. Both use medium effort. Process launch and MCP startup count toward elapsed time. Each source index is built once before timing and its build time is reported separately. Provider caching is uncontrolled.

**Use a clean, trusted automation environment for `--auto`.** Claude Code gets a process-local hook via `--settings`. The unattended Codex benchmark uses `--dangerously-bypass-hook-trust` only for its generated project. It ignores user config and refuses runs with a user hooks file, system configuration directory or project/ancestor `.codex` directory. The normal installer never changes trust settings. Inspect [the hook setup](trials/live.py) before running it.

To compare native with MCP plus project instructions, replace `--auto` with `--guidance` and choose a fresh output directory. This creates two isolated copies. Only the MCP copy receives the guidance block produced by the project setup command. Its digest differs by one Markdown file. The task prompts remain identical. Check actual tool calls before attributing any changes to FireLens.

Optionally supply `"markers":{"src/store.py":[21,34]}` in a task record to identify relevant one-based source lines. The [line audit](trials/visible.py) matches complete, stripped source lines of at least 16 characters that occur exactly once in the source tree. It removes common line-number prefixes, counts each line at most once per tool result, and records the time of the first visible marker. `repeated_lines` counts lines in multiple results. `shared_lines` counts lines visible through both MCP and native tools. `reread_lines` requires MCP to have shown the line before a native result. `native_with_overlap` counts such native results. `native_only_previous_mcp_lines` counts the subset with no other recognized lines. Unrecognized formatting and truncated output can hide a line. The counts cannot establish which lines the model used. No result text enters these counters.

Check every `trial-NNN.txt` against the corresponding question and oracle in `plan.json`. Record one line per planned attempt in `grades.txt` in zero-based trial order. Use `pass` for a correct answer that meets the fixture criteria, `alternative` for a verified correct answer to the question that differs from those criteria, or `fail` for any incorrect, abandoned or missing answer. Record the reason for each exception alongside the report.

```sh
"$py" -m benchmarks.trials.live_report "$run/codex" "$run/codex/grades.txt"
"$py" -m benchmarks.trials.live_report "$run/claude" "$run/claude/grades.txt"
```

The scorer checks trial order, preserves failed attempts and reports both grading rules. It resamples whole tasks with repeats grouped together. Codex totals add input and output from `turn.completed`, including their cached and reasoning subsets once. Claude totals sum every entry in `modelUsage`, including cache creation, reads, uncached input, output and auxiliary models. The main response counters are kept separately. Tool counts distinguish Codex wrapper calls from the native commands and MCP calls they contain. The first successful lookup excludes Claude tool discovery. Check the transcript to assess relevance.

This is a small read-only comparison of CLI-reported totals. It cannot reconcile individual provider calls or measure editing, compaction, delegation, or billing. For those questions use the broader protocol below.

### Pi and OpenCode live trials

The [synthetic runner](trials/synthetic.py) uses generated source, a structural question and a one-file control. These commands preview two repeats in both conditions. Append `--run` to send the questions and selected fixture source to OpenRouter using `openai/gpt-4.1-mini`. This consumes account usage. Provide `OPENROUTER_API_KEY` through the launching environment and run the clients sequentially to limit concurrent reservations. Use an installed FireLens CLI next to the Python interpreter, ripgrep and either Pi with MCP support or OpenCode v1 on PATH.

```sh
"$py" -m benchmarks.trials.synthetic --client pi --seed 7573 --output "$run/pi"
"$py" -m benchmarks.trials.synthetic --client opencode --seed 7573 --output "$run/opencode"
```

Each attempt gets a disposable home and fixture. Only the auto arm installs the extension and MCP server. Pi also gets the CLI skill. Check each saved answer against its oracle and inspect actual tool successes. Pi sums assistant usage. OpenCode uses the session export because the stream can omit the final step. Missing totals stay null. Retain failed attempts separately if retrying.

## Paired agent trials

This controller prepares local experiments. It never starts a model or reads personal conversations. Live trials need an explicitly authorized account, approved repositories and a usage budget. Keep per-call usage exports, plans and scored records in a private directory.

### Prepare a pilot

Pin a harness build, model revision, reasoning effort, instructions, permissions, context and usage ceilings, platform, cache state and tool versions. The settings digest should cover the shared instructions and permissions. Replace the illustrative values below in `$run/settings.json`. Choose one of `codex`, `claude`, `pi` and `opencode`.

```json
{
  "harness": "codex",
  "harness_version": "exact-client-build",
  "model_revision": "authorized-pinned-model",
  "reasoning_effort": "fixed-effort",
  "settings_digest": "digest-of-shared-settings",
  "cache_state": "cold",
  "platform": "pinned-machine-and-os",
  "timeout_seconds": 600,
  "token_ceiling": 32000,
  "context_limit": 64000,
  "firelens_revision": "exact-firelens-commit",
  "graphify_version": "0.9.130",
  "arms": "ABCDG",
  "holdout_repositories": []
}
```

```sh
"$py" -m benchmarks.trials plan "$run/settings.json" --pilot \
  --repeats 3 --seed 7897 --output "$run/plan.jsonl"
"$py" -m benchmarks.trials prepare sqlite-column "$run/attempt" \
  --public-cache "$run/public"
```

The [12 development tasks](fixtures/pilot.json) cover six public repository subsets. The default plan contains 180 attempts, with randomized arm order within each task and repeat. The controller keeps the pass criteria and optional hidden test outside the prepared tree. The FireLens tasks need the historical commit locally. Public tasks read verified cached files and exclude reference solutions. Use a new project and client home for every attempt.

For a custom plan, drop `--pilot` and supply a `tasks` array. Each row needs `task_id`, `task_family`, `repository`, `commit`, `language` and a predeclared `oracle` identifier. Use `split` set to `pilot` or `holdout`. Freeze the same `holdout_repositories` list in both plans and keep whole projects separate. Use pilot variance to size a later holdout. Run different harnesses, model builds or cache conditions in separate plans.

### Give the harness its assigned tools

Leave native search, reads, LSP, editing, tests and delegation available in every arm. Keep the prompt identical. Do not direct the agent to choose a particular tool. Keep model calls, child calls, compaction events, failed attempts and idle schema overhead in the accounting.

| Arm | Extra tools |
| --- | --- |
| A | None. Leave the harness unchanged. |
| B | Basic FireLens definitions, direct relationships and explicit expansion |
| C | Full FireLens context with presets and diff review, reuse disabled |
| D | Same schema as C, with explicit receipt issuance and reuse enabled |
| G | Pinned upstream Graphify code-only graph query, with an isolated in-memory graph per snapshot |

For stdio-capable harnesses use [the benchmark server](trials/surface.py) in a disposable project registration. The following is the server command for B. Substitute C, D or G for the corresponding attempt. Give each attempt a new cache outside the worktree. No server is registered for A. If a client cannot expose the same interface, pin and report a separate transport stratum.

```sh
"$py" -I "$src/benchmarks/trials/surface.py" B \
  --repository "$run/attempt" --data "$run/attempt-cache"
```

The MCP client owns stdin and process lifetime. The server sends no prompts. The G arm calls Graphify directly in a private worker. FireLens performs file authorization and snapshot checks around it. Refresh and indexing time count toward each attempt. Run `"$py" -m unittest discover -s tests -p test_trial_surfaces.py -v` to check tool discovery, expansion, C/D parity and edit invalidation without a live harness.

Feed only the designated `turns` to the agent. Follow the controller events in the task manifest, including the reset for the compaction case. Score using the same predeclared criteria in every arm. For `share-contract`, prepare the pinned Go image separately, then run the hidden test outside the agent session.

```sh
docker pull golang:1.26.2-alpine@sha256:f85330846cde1e57ca9ec309382da3b8e6ae3ab943d2739500e08c86393a21b1
"$py" -m benchmarks.trials.go_oracle "$run/go-attempt"
```

The [Go checker](trials/go_oracle.py) validates the unchanged supplied tests and stages only known files in a read-only, network-disabled container with resource limits. Never run arbitrary downloaded test suites directly on the host.

### Score and compare

Copy the plan into a separate JSONL file and complete every [run record](fixtures/run-record.json). Record `completed` with a Boolean `success`, or `timeout`, `abandoned` or `error` for failures. Retain the costs of failures. Keep unknown observations null. Use `usage_source` set to `provider` only for reconciled provider counters.

Record the harness's total `tool_calls` and the subsets `firelens_calls` and `graphify_calls`. Count direct requests to the standalone Graphify control only in `graphify_calls`. Internal extraction during FireLens indexing counts toward index cost. Enter zero for a verified unused tool. Older records with an omitted count leave its adoption unknown. Include `schema_tokens` even when the harness never calls the installed tool.

For each unique parent or child invocation in `model_calls` supply a stable `call_id`, numeric `input`, `cached_read`, `cache_write`, `output` and `reasoning` counters where available, and Boolean `input_includes_read`, `input_includes_write` and `output_includes_reasoning` flags. Do not also submit aggregate parent usage. [The accounting code](trials/accounting.py) counts each call once, rejects conflicting duplicates and reconciles optional summary counters. A provider summary without individual calls requires a separately reconciled `unique_model_calls` count. Keep estimated FireLens payload tokens separate.

```sh
"$py" -m benchmarks.trials report "$run/scored.jsonl" --plan "$run/plan.jsonl" \
  --output "$run/summary.json" --html "$run/summary.html"
```

Use fresh output filenames. Supplying the original plan catches missing attempts, even when every arm dropped the same task. Omitting `--html` writes JSON alone. The offline HTML uses hashed group identifiers, aggregate metrics and no external assets or scripts.

[Paired analysis](trials/paired.py) compares identical task and repeat sets. Tokens per success include all attempts divided by successes. Relative saving is one minus the candidate's tokens per success divided by the baseline's. Missing usage or zero successes can leave a ratio undefined. The report also shows both success rates, jointly successful differences, new failures, tool adoption, indexing and elapsed costs. Percentile 95% intervals resample whole tasks with repeats grouped together over 5,000 draws. An undefined draw leaves that interval unavailable.

Read C versus B for the incremental effect of task presets, D versus C for receipt reuse, and C or D versus G for standalone Graphify. Compare each arm separately against A. The report separates joint-success token differences from all-attempt totals and one-file overhead.

### Decision criteria

The pilot cannot establish broad parity. Investigate every new failure. Before a holdout, freeze any revisions to these proposed gates.

- Require a nonnegative observed pass-rate difference against A and a paired lower confidence bound above −2 percentage points.
- Target at least 25% fewer provider tokens per successful task against A with a positive lower confidence bound. Report G separately. Keep median overhead on one-file controls at or below 5%.
- Target warm in-process p95 below 100 ms on the specified 1,000-file corpus at 1,600 estimated tokens, including freshness work.
- Keep reuse off without a clear D-over-C benefit on multi-turn tasks and clean scope, stale-content and forced-reopen checks.
- Publish first-use time, memory, installation coverage, missing results and failures with the tested platform and exact revision. Billing comparisons need separate verified prices.
