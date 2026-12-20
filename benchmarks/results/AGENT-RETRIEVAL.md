# What changed in FireLens retrieval

20 December 2026 · local macOS ARM64 · Python 3.14.3 · Graphify 0.9.130

**Start with FireLens when a question needs an implementation, its call site and its test. Keep native search for a known line or an exact spelling.** On the original sampling question, both clients used fewer tokens and finished sooner with the updated MCP. Across the full five-question set, the token result depended on the client. Simply connecting the server produced zero FireLens calls in the main optional runs.

[Per-session measurements](agent-retrieval.jsonl) · [Public retrieval measurements](retrieval-coverage.jsonl) · [Timing samples](retrieval-timings.json) · [Reproduction instructions](../README.md#read-only-client-trials)

## One question, three ways of answering it

The sampling task required the formula, example timestamps, budget distribution, configuration and a test. Each row sums two fresh sessions. The native and new MCP rows came from the randomized main run. The old build used the same question and first-lookup instruction in a later diagnostic. That old-build comparison may be affected by caching or provider load.

| Client | First lookup | Total tokens | Elapsed seconds | Native calls | Successful MCP calls |
| --- | --- | ---: | ---: | ---: | ---: |
| Codex | Native | 150,213 | 50.98 | 9 | 0 |
| Codex | Old FireLens | 158,030 | 42.28 | 5 | 2 |
| Codex | Updated FireLens | 107,130 | 35.95 | 2 | 2 |
| Claude Code | Native | 171,325 | 34.50 | 12 | 0 |
| Claude Code | Old FireLens | 177,956 | 37.71 | 11 | 2 |
| Claude Code | Updated FireLens | 71,384 | 31.24 | 4 | 2 |

Both clients gave correct core answers in every row. Against native search, starting with the updated MCP used **28.7% fewer tokens in Codex** and **58.3% fewer in Claude Code**. Elapsed time fell 29.5% and 9.4%, respectively. Compared to the old MCP, tokens fell 32.2% and 59.9%. The question prompted the work, so it is a regression check with a known failure.

## Main live comparison

Each client answered five questions twice in each condition. Each task and repeat used a randomized order, with a fresh process for every attempt. Native tools remained available in all sessions. **Optional** adds the compact MCP server without changing the prompt. **First** also requests FireLens for the first lookup. The clients picked the arguments themselves.

| Client | Condition | MCP used | Correct answers | Tokens per answer | Total seconds | Tool calls | Native calls |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Codex | Native | 0/10 | 10/10 | 49,786 | 169.49 | 28 | 28 |
| Codex | Optional | 0/10 | 10/10 | 45,456 | 152.06 | 25 | 25 |
| Codex | First | 10/10 | 10/10 | 57,463 | 168.88 | 34 | 14 |
| Claude Code | Native | 0/10 | 10/10 | 43,674 | 145.21 | 45 | 45 |
| Claude Code | Optional | 0/10 | 10/10 | 44,853 | 151.85 | 45 | 45 |
| Claude Code | First | 10/10 | 10/10 | 37,159 | 136.72 | 40 | 20 |

A successful call establishes use. With zero calls, the optional rows measure ordinary run variation and the effect of having an extra tool available. They cannot show a benefit from FireLens evidence. All 20 first-lookup runs actually invoked the server. Tool counts include tool discovery and Codex wrappers. Native counts are the underlying Grep, Read, Glob or shell calls. They use different units and should not be added together.

### Which tasks benefited?

Changes below compare combined tokens and elapsed time for the two repetitions of each task, first versus native. Negative values mean lower usage or faster completion.

| Question | Codex tokens | Codex time | Claude tokens | Claude time |
| --- | ---: | ---: | ---: | ---: |
| Video sampling and budget sharing | −28.7% | −29.5% | −58.3% | −9.4% |
| Exact field uses and scoped absence | +55.6% | +30.8% | +31.6% | +16.0% |
| Indirect database migration test | +15.9% | −3.0% | +18.3% | +4.5% |
| Missing result at a known line | +7.4% | −6.0% | −43.6% | −46.3% |
| One-file limit check | +106.6% | +58.2% | +131.1% | +30.9% |
| **All five tasks** | **+15.4%** | **−0.4%** | **−14.9%** | **−5.8%** |

The sample is too small for a general claim. Paired resampling of five whole tasks, keeping repeats together, gave a 95% interval for the token change of **−12.5% to +62.2%** in Codex and **−48.4% to +46.2%** in Claude. Both span zero. See [the paired estimator](../trials/paired.py) and [the live scorer](../trials/live_report.py) for the 5,000 draws and fixed seed.

### What the clients read again

The [line audit](../trials/visible.py) checks tool results for complete, unique source lines at least 16 characters long. It counts a line once per result and sums distinct counts per session. **Repeated** means the line appeared in two or more results. **Shared** means it appeared through both MCP and native tools. The last column measures the median elapsed time from launch to the first selected relevant line. Those markers were picked by inspecting source after the main run, so these are exploratory diagnostics.

| Client | Condition | Visible | Repeated | Shared | First relevant line |
| --- | --- | ---: | ---: | ---: | ---: |
| Codex | Native | 699 | 58 | 0 | 4.93 s |
| Codex | First | 464 | 50 | 46 | 6.67 s |
| Claude Code | Native | 1,038 | 75 | 0 | 2.51 s |
| Claude Code | First | 414 | 46 | 42 | 3.50 s |

The MCP runs exposed fewer distinct source lines, yet follow-up verification still repeated much of the supplied evidence. Tool discovery and extra turns can offset shorter excerpts. Cached input alone was 441,133 tokens for native Codex and 521,462 for Codex with FireLens first. Comparing raw tool payloads misses this effect. The line audit cannot tell which lines the model understood, and it misses fragments and unfamiliar formatting.

Subtracting reported cache reads changes the picture. Across the main run, the sum of remaining input and output went from **56,731 to 53,168** in Codex (−6.3%) and **84,318 to 60,810** in Claude Code (−27.9%). This diagnostic includes cache creation. Each provider can charge for cache reads, writes and output differently, so total token usage remains the primary measure.

## Follow-up experiments

### Optional project guidance

After observing zero voluntary use, we tested `--mode guidance` with fresh, paired native controls, one run per question and client. We used the same questions without the first-lookup instruction. Each MCP copy had one added project instructions file. This experiment measures the combined setup and server availability. It does not isolate the effect of instruction wording.

| Client | Condition | Used MCP | Correct | Total tokens | Total seconds |
| --- | --- | ---: | ---: | ---: | ---: |
| Codex | Native | 0/5 | 5/5 | 233,588 | 89.94 |
| Codex | Guided | 3/5 | 5/5 | 263,418 | 81.16 |
| Claude Code | Native | 0/5 | 5/5 | 209,818 | 68.80 |
| Claude Code | Guided | 0/5 | 5/5 | 240,738 | 78.41 |

Codex used FireLens for sampling, migration and the trace. It used native tools for both simple lookups. Claude Code reported a connected MCP server in restricted mode, but made no calls. The logs do not establish whether the instructions reached the model. Guidance is opt-in. Treat a connection as availability and check tool events to verify use.

### Recheck of the two changed tasks

The main run exposed a trace at a `continue` statement whose automatic excerpt omitted the condition. We expanded the line window, retained multiline call arguments and added source excerpts when callers or tests were explicitly requested. We replayed the 23 MCP inputs from the main and guided trials on the final runtime. After removing repository-specific handles, only migration and trace responses differed. We repeated those two tasks once per condition and client on `090f46a`. Indexing the public fixtures overlapped this check, so timings are noisier. These 12 follow-up sessions are excluded from the main estimates.

| Client | Question | Native tokens | Optional tokens | First tokens | First vs native |
| --- | --- | ---: | ---: | ---: | ---: |
| Codex | Migration | 82,623 | 68,960 | 65,780 | −20.4% |
| Codex | Trace | 50,616 | 40,118 | 66,075 | +30.5% |
| Claude Code | Migration | 68,202 | 67,564 | 61,565 | −9.7% |
| Claude Code | Trace | 39,574 | 31,993 | 22,933 | −42.1% |

All four first-lookup sessions called FireLens. Replaying their inputs on the final runtime matched all four normalized responses. Neither client used it in the four optional sessions. All 12 answers met the substantive criteria. The automatic trace replay now shows the conditions, warning and caller arguments in about 344 tokens. The earlier 145-token response omitted the conditions. The new evidence improves that response directly. The sample cannot establish that the edits caused the changes in total session usage.

## How to read the results

- **Builds.** The original FireLens was `8f18cce`. Main sessions used `88d85b7`, guided sessions used `319ae96` and follow-up sessions used `090f46a`. The last two runtime fixes affect cache validation and pagination. We reran unpaged MCP inputs on the final runtime (`ef579e3`) and ran both test suites. We did not repeat all 96 model sessions on that revision. The compact production MCP server ran over stdio, configured for each process and rooted at one temporary copy. The [server adapter](../trials/surface.py) uses the same `create_mcp_server` as the installed entry point.
- **Sources.** One authorized application snapshot supplied the sampling and occurrence tasks. Its 1,458 eligible files omitted project instructions. The other three tasks used 67 Python files from [the historical fixture](../fixtures/reference.py) at `7a8b1dbc`. Each series reused its temporary copies across fresh client processes. We checked the digest after every attempt. Only the guided condition added a Markdown file. No code in either inspected snapshot was executed. Private prompts, answers, source and client event logs are excluded from the published records.
- **Accounting.** Codex CLI 0.179.0 ran `gpt-6.3-astra`. Claude Code 2.1.353 ran `claude-opus-5-5`. Both used medium effort, a 180-second timeout and read-only tools. Claude Code ran in restricted mode with explicit MCP configuration. Codex ran with its read-only sandbox, user configuration ignored and subagents disabled. There was no forced tool budget. The prompt requested an answer of at most 160 words with source citations. The two clients ran concurrently, with serial sessions per client. Provider caching was uncontrolled.
- **Cost boundary.** Seconds run from launching the client to its exit and include tool startup. The initial warm index was built separately for each client, taking roughly 30 seconds for the application and 2 seconds for the smaller fixture. No prior evidence reuse was enabled. Totals count reported input, including cached tokens, and output once. Codex uses `turn.completed`. Claude sums `modelUsage`, including auxiliary models and cache writes. The main-response total is also retained. The totals describe usage. They cannot establish billing savings. Compare conditions within the same client.
- **Reproduction.** Main seeds were 7897 for Codex and 2718 for Claude. Guidance seeds were 4117 and 4217. The two-task recheck used 8759 and 3491, with the trace before the migration task in the input manifest. The original-build control included only sampling with FireLens first, twice per client. The 96 [safe trial rows](agent-retrieval.jsonl) distinguish `main`, `guidance`, `recheck` and `legacy`. Use the same task order, prompt constraints and client flags from [the runner](../trials/live.py). The private questions cannot be fully reproduced from a public checkout.

### Grading and uncertainty

We checked the answers against the source by hand. This was a single unblinded review. We assessed the requested behavior and citations. Some answers exceeded the word target. We did not grade length, prose quality or every incidental claim.

- Sampling required the minimum-one, half-up frame count, equal-interval midpoints, the default example, first-frame coverage before additional rounds and a relevant test. The exact identifier task required all three sites and a scoped conclusion about downstream uses.
- The [historical tasks](../trials/pilot.py) have stricter reference criteria. The migration question asked for *a* relevant test. The answers selected `tests/test_storage_locking.py:205–252`, calling `initialize` at line 243. The helper is called at `app/storage/database.py:474`. The test asserts a separate inline migration, so it cannot establish branch coverage for the helper. We accepted the source-backed path. The strict fixture calls for `tests/test_retrieval_core.py:383–408` and specifically line 397. The recheck also contained one answer mentioning that range without the exact call line.
- Some one-file answers correctly cited the check and explained negative and zero values, while omitting the function name, the ordering of the open or the result of a zero-byte read. We accepted the requested answer and marked these omissions separately. All trace answers needed all three discard conditions, the caller and the warning.

We retained `alternative` grades so both interpretations can be audited. In the main run, applying the stricter fixture criteria reduced **every Codex condition to 6/10** and **every Claude condition to 8/10**. It did not change which condition won on accuracy. The test shows no correctness gain. Failures and incomplete attempts would remain in the denominator. No attempted session in these four recorded series was dropped.

To recompute the main paired estimates from the sanitized rows, run this from the project root in the benchmark environment.

```sh
"$py" - <<'PY'
import json
from pathlib import Path
from benchmarks.trials.live_report import summary

path = Path("benchmarks/results/agent-retrieval.jsonl")
rows = [json.loads(line) for line in path.read_text().splitlines()]
for client in ("codex", "claude"):
    main = [r for r in rows if r["client"] == client and r["series"] == "main"]
    print(client, summary(main))
    print(client, summary(main, strict=True))
PY
```

## Offline evidence and cost

We indexed the same source bytes for each build, with separate data directories. All measurements below concern tool output, independent of the model sessions. The meter uses `o200k_base` through `js-tiktoken` 1.0.21. Temporary paths and navigation handles can change counts slightly. The application snapshot excluded two instruction files. In the timing data, `supplied_queries` starts with the three-word request and then follows the original Claude request order.

| Check | Original | Updated |
| --- | ---: | ---: |
| [First-response regression](../fixtures/discovery.py) | 3/8 | 8/8 |
| Tokens across the eight cases | 3,739 | 1,457 |
| Three-word implementation request | 1,216 tokens | 767 tokens |
| Formula, caller, default and test in that response | Missing formula | All four |
| Replay of the 18 supplied Claude argument sets | 21,514 tokens | 11,061 tokens |
| Three-site identifier, locations only | 1,109 tokens | 57 tokens |
| Eleven-site configuration name | 3,175 tokens | 545 tokens |

As a transport check, the project’s `firelens-mcp` executable returned the same bytes as the final trial server on all 19 requests against the same index. We also checked the CLI on the implementation question, a three-query batch and exact occurrences. The source digest was unchanged.

The discovery test rewards answer-bearing code and correctly directed links. It covers a second declaration in the same file, unrelated UI and documentation, a far-away assertion, spelling variants, an ambiguous name, an absent name and a product question. The 18-call replay holds inputs fixed. The new tool replies might cause an agent to choose a different next step, so the **48.6% reduction** applies to raw responses only.

In the separate 15-case [structural diagnostic](../diagnostics.py), the fixed native script returned all required evidence in **10/15** cases for 2,127 tokens. Basic direct lookups returned **12/15** for 4,427 tokens. The full MCP returned **15/15** for 5,463 tokens. The script is a fixed search and diff strategy. Compare real client behavior using the live trials above.

### Warm response time

On an Apple M4 Max with macOS 15.7.9, each request included content verification. We randomized the order of methods with seed 310 and warmed up twice. The persistent server used the updated index before timing. Indexing and startup are separate. Elapsed milliseconds are local measurements with no model work.

| Operation | Median | p95 | Measurements |
| --- | ---: | ---: | ---: |
| Python-only ripgrep | 11.5 | 12.7 | 20 |
| Ripgrep across all eligible files | 16.3 | 17.6 | 20 |
| Original MCP request | 188.3 | 203.5 | 20 |
| Updated MCP request | 101.5 | 110.5 | 20 |
| Three independent MCP requests | 294.3 | 306.2 | 12 |
| Same three queries sharing one snapshot | 114.2 | 119.8 | 12 |
| Original server initialization | 326.0 | 327.6 | 6 |
| Updated server initialization | 326.0 | 326.5 | 6 |

The original regular expression returned 345 tokens on Python and 615 without a type filter. It found the definition and call, with no formula in those matching lines. Ripgrep remained faster and smaller for locating text. The updated MCP reduced median latency by **46.1%** relative to the prior build and supplied the implementation. The batch used a total budget of 3,048, giving each query 1,000. Its text contained all three standalone answers. Sharing a snapshot reduced the median for this batch by 61.2%. Startup had one warmup. With so few samples, p95 is sensitive to outliers.

### Freshness, edits and storage

The [mixed corpus](../performance.py) contains 1,000 eligible files, 100 ignored files and nested exceptions. Three warmups preceded 16 measured requests per build. Values below are in process, comparing `8f18cce` with the retrieval code in `c1d3535`. The initial index and individual edit are single observations.

| Measurement | Original | Updated |
| --- | ---: | ---: |
| Initial index | 2,421 ms | 2,416 ms |
| Warm request, median | 88.6 ms | 39.4 ms |
| Warm request, p95 | 93.1 ms | 48.0 ms |
| Refresh after one Python edit | 1,851 ms | 1,763 ms |
| SQLite bytes | 5,054,464 | 5,160,960 |

Grouping ignore rules preserved all 54,000 decisions in an additional generated comparison with the previous matcher. The scan still reads and hashes eligible bytes on every independent request. A same-size edit with its modification time restored invalidates the next request. A copied old application index went stale on the policy change, rebuilt once, then served the same response again with extraction disabled. The declaration lookup table added about 2.1% to storage on the mixed fixture. Rebuilding a large existing index can be much slower than a warm request.

## Public repository check

We reran [Agent Retrieval Bench](../README.md#reproduce-the-retrieval-update) on the old and final retrieval code. The first eight projects informed the ranking fixes. An interim version had cut first-three hits on those projects from 25 to 18. We corrected this by preserving whole spellings on keyword lists, checking neighboring name parts, and restoring file diversity. We froze the changes before scoring the second group, which excluded all projects in both earlier manifests. No further tuning used those predictions.

Each query gets the same projected terms and a 2,000-token ceiling. A hit means at least one target file was cited. Paths supplied by the question do not count. A correct abstention means an empty result on a question with no target. A false abstention means an empty result on a positive question. The token average includes negative queries. We retained questions with no eligible target. Each group also includes a fixed line search that scores the number of distinct matching terms, keeps one line per file and returns up to 20 files. It cannot adapt its search like an agent.

| Sample | Method | First three | Anywhere | Correct abstentions | False abstentions | Mean tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Development | Fixed line search | 14/68 | 28/68 | 0/17 | 0 | 529 |
| Development | Old FireLens | 25/68 | 34/68 | 0/17 | 0 | 1,717 |
| Development | Updated FireLens | 28/68 | 39/68 | 6/17 | 1 | 837 |
| Holdout | Fixed line search | 4/42 | 5/42 | 1/4 | 3 | 556 |
| Holdout | Old FireLens | 12/42 | 13/42 | 0/4 | 0 | 1,611 |
| Holdout | Updated FireLens | 13/42 | 14/42 | 2/4 | 1 | 886 |

**What transferred.** The eight development projects contributed 85 tasks from 40 distinct eligible snapshots. Three additional positives gained a top-three hit and none lost one. On the 46 holdout tasks across 24 snapshots, one extra test lookup gained a top-three hit and none lost one. The average output shrank 45%. Mean reciprocal rank of the first target slipped from 0.238 to 0.234 because some targets moved lower. Mean fraction of target files found per positive rose from 26.2% to 28.6%. The holdout provides stronger evidence for smaller responses than for better ranking.

**What failed.** All 36 positive Transformers queries had an eligible target. FireLens still missed 22 entirely. The other six positives were from Ruff. The [historical corpus reader](../arb/corpus.py) keeps only Python files in Python-dominant snapshots for compatibility with a previous control. All six positive Ruff questions required Rust files. One of these six accounted for the new false abstention. The four negative questions were also all from Ruff.

To measure the impact of the filter, we repeated only the ten Ruff tasks across eight snapshots with other supported languages retained. All six positives now had eligible targets. Both FireLens versions hit **0/6** in the first three, **1/6** anywhere and abstained on **0/4** negatives. The fixed line script had the same counts. Average payloads were 1,669 tokens for the original, 737 for the update and 531 for the line script. Missing inputs explain only part of the weakness on these review comments. The [raw data](retrieval-coverage.jsonl) labels these ten repeats `sensitivity` and keeps them out of the primary counts.

The source archives contain truncated prefixes. A correct file can contain an irrelevant excerpt. These tests measure citations, without establishing answer quality or proving a call edge. The small number of distinct projects limits generalization. Future tuning needs another independent sample.

## Implemented changes

| Area | Behavior and boundary |
| --- | --- |
| [Declaration discovery](../../app/search/discovery.py) | Exact names come first. Rank multiword matches using name components, limited spelling variants, path and line evidence. Keep competing names separate and abstain from automatic graph expansion on ties or a saturated shortlist. |
| [Occurrence lookup](../../app/storage/database.py) | `literal` finds case-sensitive whole identifiers or fixed single-line substrings in indexed bytes. Return grouped numbered lines, with a visible cap of 200. A missing code-shaped name can use this route automatically. Exact mentions do not establish a relationship. |
| [Response packing](../../app/search/packing.py) | Prioritize short implementations, call sites and uses, test inputs and assertions. Keep line numbers for disjoint excerpts and paged source. Show field matches as candidates and indirect tests as inferred. Retain imports on request and in module outlines. |
| [Snapshots](../../app/indexing/walker.py) and [batching](../../app/search/context.py) | Combine adjacent compatible ignore patterns. Recheck the eligible bytes on each independent request. Two to five related queries can use one verified snapshot with a shared budget and separate continuation cursors. |
| [Index migration](../../app/indexing/indexer.py) | Format 5 caches refresh automatically on the new policy. Missing declaration search metadata or a missing table also invalidates an old generation. Source and index directories remain separate. |
| [Client setup](../../app/interfaces/client_config.py) | The MCP description distinguishes questions, names, locations, literal mentions and grouped queries. Optional project guidance can be previewed and removed separately from server registration. See [usage and setup](../../README.md#project-client-setup). |
| [Verification](../README.md#read-only-client-trials) | Added a first-response fixture, a mixed corpus with nested ignores, per-client trials, paired scoring, source overlap counts and strict versus alternate grades. All 292 unit tests passed with the default runtime and again with the optional language and Pascal extras. |

For a bounded implementation question, ask for `task="understand"` with distinctive words. Use direct reads for a known range and native text search for simple occurrences. Check client events when evaluating adoption. A client can discover an MCP server and never use it.
