# Automatic routing and verification reads

20 December 2026 · macOS 15.7.9 ARM64 · Python 3.14 · Graphify 0.9.130

**Use automatic routing selectively.** Claude Code and Codex both answered the original video sampling question with fewer tokens and less elapsed time. Across five questions, Claude Code saved tokens and Codex spent more. The strongest improvement was getting the right evidence into the first lookup. Searching for an exact spelling or opening a known file still favors native tools.

[Reproduce the checks](../README.md#read-only-client-trials) · [Claude Code and Codex sessions](harness-routing.jsonl) · [Pi and OpenCode attempts](extension-trials.jsonl) · [Client checks](harness-checks.json) · [Offline measurements](routing-diagnostics.json) · [Earlier retrieval work](AGENT-RETRIEVAL.md)

## What changed

- **Discovery.** The original search let unrelated occurrences of a rare word outrank the right function. Early file diversity could then drop the function altogether. The [earlier changes](AGENT-RETRIEVAL.md) added declaration ranking, literal occurrences, focused caller and test evidence, and shared verification within a batch. This comparison starts with those changes in place at `c02a8aa`.
- **Tool choice.** Optional MCP alone saw zero calls in the earlier main comparison. A [shared policy](../../app/core/routing.py) now chooses a first lookup from prompt intent and available tools. [Client capabilities](../../app/interfaces/harnesses.py) determine delivery. A silent decision leaves the agent alone. The router never reads a source file, calls a model or builds an index. A cache existence check can defer low-confidence requests. An installed MCP server can still add schema and startup cost on silent turns.
- **Evidence.** A complete body, a few lines of an inferred test and a candidate field match carry different guarantees. [Packing](../../app/search/packing.py) distinguishes missing source from match confidence, keeps call arguments, later uses and test expectations, and subtracts only whole lines already supplied for that file and view. Equally distant test paths rotate across files. A referenced call retains its line. [Focused expansion](../../app/search/focus.py) can fetch a specific missing expression. These textual candidates cannot prove control flow.
- **Reuse.** Within one response, overlapping items share lines automatically. Between requests, [receipt reuse](../../app/search/reuse.py) requires a compatible parent and an explicit opt-in. A changed file, different recipient, missing receipt or explicit reopen cannot silently remove needed evidence. The live comparisons used ordinary stateless MCP.

## Main comparison

The `paired` series used `c3d1b07`. Each client answered the same five questions twice in each arm. Each task and repeat had a randomized arm order. Every session started a fresh process. **Native** had the client's read-only tools. **Auto** added the compact MCP server and the real prompt handler. Both arms got the same user prompt. The model chose the tool and arguments.

| Client | Arm | Task answers | Total tokens | Total seconds | Tool turns | Native calls | Successful MCP calls |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Claude Code | Native | 10/10 | 439,435 | 133.19 | 49 | 49 | 0 |
| Claude Code | Auto | 10/10 | 350,037 | 124.78 | 38 | 26 | 6 |
| Codex | Native | 10/10 | 496,380 | 161.33 | 27 | 27 | 0 |
| Codex | Auto | 10/10 | 516,281 | 159.42 | 29 | 17 | 6 |

Both agents used FireLens first on **12 of 12** routed requests. All **eight** exact-name and one-file controls had silent hooks and zero MCP calls. Discovery calls and Codex wrappers count toward tool turns. One wrapper can issue multiple operations. Native calls count underlying commands, searches and reads.

Each change below compares the sum of two auto sessions with their two native controls. Negative numbers mean lower usage or less time.

| Question | Claude tokens | Claude time | Codex tokens | Codex time |
| --- | ---: | ---: | ---: | ---: |
| Video sampling, budget and test | −47.5% | −12.0% | −32.1% | −29.3% |
| Trace a discarded search result | −13.7% | −19.4% | +8.4% | +0.3% |
| Find an indirect migration test | −5.3% | +7.0% | +51.9% | +23.4% |
| Exact occurrences and absence | +7.9% | +0.1% | +0.4% | +10.6% |
| One file and a limit | +10.0% | −12.0% | +2.6% | +7.7% |
| **All five** | **−20.3%** | **−6.3%** | **+4.0%** | **−1.2%** |

On sampling, Claude Code went from 163,316 to 85,764 tokens and 16 to five native calls. Codex went from 158,890 to 107,844 tokens and nine to two native calls. Both arms exposed all 11 tracked evidence lines on both repeats. On the migration question Codex still made seven native calls plus two MCP calls across the two repeats. The result cost 61,375 extra tokens, outweighing the sampling saving of 51,046.

These totals include reported cached input. In Codex the cached portion rose from 439,520 to 465,535. Subtracting cache reads leaves 56,860 to 50,746 in Codex and 75,579 to 66,422 in Claude Code. That diagnostic includes cache creation. It cannot predict a bill. Silent controls also vary with model choices and caching.

**Uncertainty.** The 95% intervals for token savings per correct task were −1.8% to +39.6% in Claude Code and −36.6% to +22.4% in Codex. Both include zero. The [scorer](../trials/live_report.py) resamples whole tasks with both repeats together, using 5,000 draws and seed 701. These are five development questions. They cannot establish an overall win or forecast changes to editing, review or long conversations.

## What happened to verification reads?

The [audit](../trials/visible.py) recognizes a stripped source line at least 16 characters long if it occurs only once in the supplied tree. Each line counts at most once per result. Counts below sum the per-session counts. A repeat can come from two native results, two MCP results or both tools.

| Client | Arm | Distinct lines | Repeated lines | Lines read natively after MCP | Tracked lines visible | Median time to first tracked line |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Claude Code | Native | 1,023 | 82 | 0 | 48/50 | 2.23 s |
| Claude Code | Auto | 561 | 69 | 49 | 48/50 | 3.37 s |
| Codex | Native | 763 | 54 | 0 | 47/50 | 4.35 s |
| Codex | Auto | 448 | 25 | 17 | 48/50 | 6.31 s |

The absolute number of repeated lines fell by 16% in Claude Code and 54% in Codex. The proportion repeated rose in Claude Code because the total visible set shrank faster. Six native results in each client overlapped earlier MCP evidence. All twelve added another recognized line. The audit cannot tell whether the agent needed that line, understood the first result or saw a fragment in a different format. It gives no basis for blocking verification reads.

FireLens supplied the first tracked line on all routed sessions, yet the median first tracked line arrived later. The gain on sampling came from fewer subsequent operations. No main session needed a second MCP call. These results measure routing and first-response quality together. They cannot establish an independent live saving from reference expansion or receipts.

## Diagnostics and retest

**Pilot, 60 sessions.** At `ce5fa03`, the hook emitted the intended six hints and four silent outcomes per client. Claude Code used MCP for only one of six hints, Codex for all six. The explicit first-lookup diagnostic caused all 20 calls, including on simple tasks. Auto used 454,215 versus 397,075 native tokens in Claude Code and 500,358 versus 462,017 in Codex. The explicit-first arms used 440,447 and 591,549. Inspection showed that clients expose different tool names and Claude can defer discovery. The next version named the advertised tool, supplied valid strategy options, mentioned ToolSearch where applicable, and restored downstream uses and final test assertions. The main comparison above used fresh controls after these changes.

**Follow-up, 16 sessions.** The main trace could omit the start of a function and the caller's inputs. Several tests from one file crowded out a relevant migration test. At `21036c6`, compact debug bodies and caller arguments fit together, and test selection covers more files at the same graph distance. Replaying all 12 main MCP calls on the packaged build changed the eight trace and migration responses. All four sampling responses matched after normalizing opaque handles. The two silent tasks issued no MCP calls. We reran both changed questions with fresh controls, keeping these results separate from the main comparison.

| Task and client | Native tokens | Auto tokens | Change | Native seconds | Auto seconds | Repeated lines, native → auto |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Trace, Claude Code | 75,725 | 63,990 | −15.5% | 29.41 | 25.69 | 9 → 1 |
| Trace, Codex | 109,318 | 87,947 | −19.5% | 34.49 | 29.33 | 21 → 2 |
| Migration, Claude Code | 127,666 | 138,907 | +8.8% | 41.15 | 39.23 | 18 → 8 |
| Migration, Codex | 91,108 | 120,991 | +32.8% | 30.62 | 35.55 | 4 → 7 |

All eight auto runs used MCP first. The trace improved in both clients. Claude explicitly requested callers alone in both trace calls, so its native follow-up still needed the definition. A relevant migration path now appeared in MCP, but verifying which column the test actually exercised remained expensive. Across this two-task retest, Claude Code saved 0.2% of tokens and Codex spent 4.2% more. All eight recorded MCP results matched the installed wheel after handle normalization.

## All supported clients

A clean installation of the `21036c6` wheel passed preview, apply, repeat install, discovery and removal in a temporary project for each client in both default and auto modes. No personal settings were changed.

| Client and tested version | Route | Strongest check |
| --- | --- | --- |
| Claude Code 2.1.353 | UserPromptSubmit | Live paired sessions, including deferred tools |
| Codex CLI 0.179.0 | UserPromptSubmit | Live paired sessions with hook output recorded |
| Pi 1.10.0 | before_agent_start | CLI skill discovery, loopback and live sessions with MCP also installed |
| OpenCode 1.15.11 and 2.6.6 | Project plugin | Both versions completed loopback tool calls. Live sessions used v1. |
| Gemini CLI 0.74.1 | BeforeAgent | Connected MCP and completed both loopback tool calls. Live login required renewal. |
| Cursor Agent 2026.12.15-99da7c2 | Static project rule | Approved the disposable server and listed its tool. No signed-in model run or editor rule-adherence test. |

In the loopback tests a scripted local model chose the advertised MCP tool when the real client supplied the structural hint. The next request had to contain the definition and caller. A single-file control had to arrive without the hint and return source via the client's native read. This verifies the client integration only. Cursor's project rule cannot classify a prompt dynamically.

### Pi and OpenCode live checks

Both clients used `openai/gpt-4.1-mini` through OpenRouter, a generated rounding function with a caller and threshold test, and a single-file configuration question. Two repeats per task and arm used seed 7573. No private application source entered these trials. These small fixture results have different models, tasks and accounting from the main comparison.

| Client | Structural MCP successes | Control MCP uses | Native → auto tokens | Native → auto seconds | Native calls, native → auto |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pi | 1/2 | 0/2 | 24,781 → 32,843 | 28.59 → 30.52 | 17 → 16 |
| OpenCode v1 | 2/2 | 0/2 | 120,008 → 36,130 | 46.08 → 22.70 | 28 → 3 |

**Recovered pairs only.** The first schedule finished 11 of 16 attempts. Provider credit reservations caused failures, and one stream ended without a final answer. Six additional attempts completed the five missing cases. The table takes the first completion per client and trial across `paired`, `retry` and `serial`. The failed Pi attempt took 13.68 s and reported 16,610 tokens. Five failed OpenCode attempts took 15.36 s and have unknown usage. Total spend including failures cannot be compared reliably. All completed pairs answered the core arithmetic and configuration questions, with some imprecise citation ranges. No exact-citation parity claim follows.

The structural question explains the difference. OpenCode made zero native calls after MCP on both repeats. Its two native controls used 26 calls. Pi used MCP successfully once and still performed five native operations on that run. On the one-file control, both clients used more tokens with the extension and tool installed. The separate 16-session `pilot` used seed 7342. One Pi call had invalid arguments and neither structural session used MCP successfully. OpenCode succeeded twice, but its streamed totals omitted the terminal step. Those counters remain null. The paired run uses exported OpenCode sessions and summed Pi assistant usage.

## Offline checks

The [discovery regression](../fixtures/discovery.py) passed 8/8 on both `c02a8aa` and `21036c6`. The [structural replay](../diagnostics.py) used one pass over 15 scenarios with an 800-token budget per request. The counts use `o200k_base` via js-tiktoken 1.0.21.

| Strategy | All expected evidence | Visible tokens |
| --- | ---: | ---: |
| Fixed literal commands or diffs | 10/15 | 2,127 |
| Definitions and direct relationships | 12/15 | 4,573 |
| Production task presets | 15/15 | 5,634 |
| Presets with explicit receipts | 15/15 | 5,221 |

The fixed commands cannot adapt as an agent can. Their result sizes exclude later verification. Both preset arms also passed 15/15 on the prior build, at 5,455 and 5,026 tokens. New source labels and caller context cost space. Reuse saved 7.3% on the current scripted mix. The [overlap regression](../../tests/test_receipts.py) requests three intersecting seven-line windows. With receipts it sends seven, five and zero source lines while retaining all 12 distinct lines. Forced expansion still returns the requested source.

Replaying the original implementation query on the same authorized snapshot produced the sampler definition, midpoint calculation, default, queue rotation, expected timestamps and final assertion in 839 tokens. The previous build already found the implementation in 771 tokens. The original failing MCP result had about 1,212 tokens. The 18 other supplied request shapes yielded 11,243 tokens versus 11,056 on the previous build. The compact tool schema grew from 605 to 638 tokens. Opaque handles can change encoded length.

On this machine a new installed `firelens route --client claude` process took 28.49 ms median and 30.91 ms p95 for a hint, 28.45 and 30.25 ms for silence, with 25 runs each. Twenty alternating warm pairs measured 11.30 ms median for the original Python-only ripgrep command and 92.38 ms for the richer sampling result over persistent MCP. Their p95 values were 12.44 and 104.39 ms. Raw lexical search remains faster. The live results include process startup, agent decisions and follow-up calls.

The default and full grammar suites each passed 333 tests. The wheel was built offline and installed in a fresh environment. The offline checks and client fixture runs used separate, disposable index directories.

## Method and grading

- Claude Code ran `claude-opus-5-5` and Codex ran `gpt-6.3-astra` at medium effort with a 180-second timeout. The [runner](../trials/live.py) passed the generated command hook to each process and copied its output to measure delivery. Claude retained read-only tools and ToolSearch. The unattended Codex runner isolated the trusted fixture hook as described in the [instructions](../README.md#read-only-client-trials). Normal installation requires client trust.
- The application snapshot supplied 1,458 files. The [historical fixture](../fixtures/reference.py) supplied 67 files from `7a8b1db`. Both arms saw identical source digests. The main index builds took 32.25–32.63 s and 2.24–2.45 s respectively before timed runs. Each later request verified freshness. A first request against a new project has to pay the indexing cost.
- Seeds in Claude Code / Codex order were 7319 / 7123 for the pilot, 8647 / 8131 for the main comparison and 9687 / 9431 for the follow-up. The pilot used a frozen build while setup work continued in the checkout. Its checkout metadata recorded `ea50ac7`. The tested archive was `ce5fa03`.
- Grades concern the requested facts and relevant citations. They do not assess style, length compliance or every incidental claim. The strict historical oracle gives 8/10 in each main Claude arm and 6/10 in each main Codex arm. All migration answers used the valid caller at `tests/test_storage_locking.py:243` instead of the fixture's preferred site at `tests/test_retrieval_core.py:397`. Both reach `initialize`. The former test asserts a separate inline migration. Static links cannot prove coverage of the helper's missing-column branch. The Codex one-file answers addressed negative and zero limits but omitted extra details required by the historical rubric. These are marked `alternative` in both arms.
- The archived counters exclude transcripts and application source. Use the [private input format](../README.md#read-only-client-trials) to run custom cases. The historical and generated fixtures can be exercised without access to the original application.

Recompute the main usage and paired intervals from the checkout without running a model.

```sh
uv run --frozen python - <<'PY'
import json
from pathlib import Path
from benchmarks.trials.live_report import summary

path = Path("benchmarks/results/harness-routing.jsonl")
rows = [json.loads(line) for line in path.read_text().splitlines()]
for client in ("claude", "codex"):
    paired = [r for r in rows if r["client"] == client and r["series"] == "paired"]
    print(client, summary(paired))
    print("Strict grades", summary(paired, strict=True)["arms"])
PY
```
