# Development checkpoints

[Release handoff](#release-handoff-at-1df24e1) · [Platform coverage](#language-coverage-by-installation) · [Latency and memory](#release-latency-and-resource-use) · [Public retrieval](#public-retrieval-on-separate-repositories-at-f98f43f)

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

## M4 at 5223482

Git views, review selection, presets, supplemental syntax, directed bindings and [the capability grid](LANGUAGES.md) are in place. The locked core suite at 2242b5e passed 134 tests with networking disabled. The subsequent preset and graph checks passed 24 tests. The extended language and provider checks passed in both environments. The alias and content parity checks passed in the language environment. Reproduce the full run with the commands in the [benchmark guide](../README.md).

The staged fixture yields `-    return total - 5` and `+    return total - 4`. Its working tree yields the change to 3. Deleting the function yields `HEAD caller checkout.py:4`. References bind to the source view. Moves with unchanged content are recognized when there is a unique source and destination. Other moves can appear as a deletion and an addition. Large changed regions are explicitly capped. Missing history returns an unsupported result without preventing ordinary context requests.

All 40 primary declaration and range examples were found with optional grammars. All negative, malformed, deletion and review fixtures passed. Direct calls on the Fortran, VB.NET and Pascal probes remain incomplete. The public sample had 133 recovered ranges and six warnings for files with incomplete parses. This check measures extraction on the selected source files, without executing their tests.

[Performance data](performance.json) came from the default dependency set on one Apple M4 Max, with networking denied to the timed process tree. The generated source tree has 1,000 files and 236,025 bytes. The 1,600-token request took 46.011 ms median and 49.550 ms p95 over 40 warm samples. Full content reconciliation took 45.148 ms median and 48.678 ms p95. Three warmups precede the samples. These are in-process service times including rendering. Import and runtime setup took 71.985 ms. Initial index and first context took 2.521 s, including 2.463 s for indexing. An unchanged index check took 44.921 ms. A single edit took 2.434 s to rebuild all structural links with incremental FTS updates. The DB occupied 2,871,296 bytes. Sampled aggregate peak RSS was 194,035,712 bytes, including the worker. Summing RSS may double-count shared pages. This small generated corpus does not establish timings on large files, other platforms or hardware.

The next checkpoint evaluates fixed-budget retrieval before optional receipt reuse. No model account or token usage is involved in these observations.

## M5 pre-reuse diagnostic at 6a9a59c

The [scripted diagnostic](../diagnostics.py) ran 14 fixture scenarios three times each with randomized arm order in new local repositories. The [records](replay.json) include the exact payload-only o200k_base counts, estimates, timings, control results and calibration samples. The single MCP schema serialized directly to 484 tokens in this measurement. Harness wrappers and tool descriptions may add overhead. The Python service itself uses a UTF-8 byte estimate. On the 42 calibration samples its aggregate was 1,635 estimated versus 1,424 encoded tokens. Individual outputs can undercount, especially opaque identifiers.

A uses a fixed literal search, source-line read or native diff. B adds definitions and callers with progressive detail. C uses the task-specific FireLens request. G calls Graphify's local graph query with a short name and uses the same native fallback for file reads and diffs. These are forced, single-strategy observations, with no harness interaction or adaptive retries. The token ceiling is applied to all rendered responses. Fixtures check the presence of the required evidence and selected exclusions. The independent unit and transport tests check exact lines and edge semantics.

C returned the expected evidence for all 42 scenario repetitions, B for 33, A for 30 and G for 15. These hand-picked fixtures favor the retrieval contract they specify. C delivered more text overall than each control, including 8,120 encoded tokens versus B's 5,588. This is a reason to keep native file tools for simple tasks. It says nothing about agent success, total model usage or cost. The next experiment is explicit, opt-in reuse for repeated requests only.

## M5 at 88411ac

Added private receipt storage, scope and coverage checks in the packer, CLI opt-in and reset, MCP recipient separation and concurrency handling. The network-disabled language environment passed all 170 tests in 54.625 s. The protocol cases include new callers, upgrading signatures, forced reopening, compaction and two recipients. The unchanged line now reads `definition pricing.py:1-2 pricing.discount [location, unchanged …]` and includes a working reference. Queries without an explicit parent always return normal evidence.

[Paired C and D replays](reuse.json) add one seven-request session to the previous 14 scenarios. Both arms exposed the expected evidence in 45 of 45 scripted runs each. Three repeats of the long session delivered 8,051 encoded response tokens in C and 6,221 in D, including receipt strings. For the shorter cases combined the counts were 7,717 in C and 8,569 in D. D adds overhead on a simple lookup. Receipt arguments, model traffic and adoption are outside these payload measurements. Keep reuse experimental and off by default. Independent fixture checks cover scopes and invalidations, including changed bytes outside a declaration on the same source line. A separate stress run of 160 overlapping reads passed after bounded reader admission retries.

The next checks compare fixed-budget retrieval on pinned public data and exercise disposable client configurations. No normal agent trial has been authorized.

## Public retrieval diagnostics at 2df8d3d

[Agent Retrieval Bench](https://github.com/eyuansu62/agent-retrieval-bench/tree/9e4d68937f29d5967afd62f4f6a24c1478298133) publishes [frozen data](https://huggingface.co/datasets/eyuansu71/agent_retrieval_bench/tree/5901e1ee3aff048290db72edf9c63bc498b79ea3). The [manifest](initial/arb-manifest.json) identifies each upstream project, base commit and source digest. The five release archives are verified against pinned SHA-256 digests. The first run with the size cutoff of 1,000 release files per snapshot covered 248 questions over 14 repositories. It made 4,236 observations over 228 release snapshots, corresponding to 173 distinct repository and commit pairs. Limits were fixed before reading predictions. These are development diagnostics. They cannot serve as unseen holdouts.

[The first results](initial/ARB.md) show that the anchor-first context adapter underperformed on natural questions. At 2,000 tokens the first three eligible citations hit a target on 5.45% of 202 positive questions, compared with 43.07% for v5 lexical search and 28.22% for Graphify. The context adapter often anchored on a given file with no usable outbound evidence or a trace line beyond the available prefix. Pure text queries to the graph search adapter also fell through to lexical search on this sample. Neither v5 search nor the context adapter abstained on any of 46 negatives. Failure to abstain is a known limitation. The fixture results do not generalize to arbitrary issue text.

A total of 17,199 of 62,731 source file rows were truncated prefixes. The parser in the archived reference rejected 4,311 of 16,510 Python inputs. The comparisons keep all target files in the denominator, including absent or rejected ones. Repeated snapshots appear in those counts. The labels grade files, so the benchmark cannot establish edge precision. No source code, public question text, private provider data or future patch is distributed in these measurements. The identified upstream projects retain their own licenses.

The local planning and reporting tools at 76259e4 passed 11 tests, including grouped resampling, failed attempts, incomplete pairs and conflicting call IDs. No provider-reported usage or real harness success data is available. The next retrieval check preserves this initial outcome and compares an explicit lexical recovery strategy under the same output ceiling.

## Recovery evaluation at 2d6f89d

The repeat run recorded at d7bf9c4 used the same 248 questions and matched all 228 original snapshot digests. All 5,724 rendered results stayed within their o200k_base budget. The comparison includes two strategies that use the public context tool. One sends six distinctive terms as a text query. The other first requests compact locations when a frame is available and spends the balance on a query when no additional file appears. Both responses count. The root instructions and source references can still be used without these strategies.

At 2,000 tokens, text-first hit a target in the top three eligible paths on 96 of 202 positives (47.52%). The two-request strategy did so on 95 (47.03%), the original anchor strategy on 12 (5.94%), v5 lexical on 87 (43.07%) and standalone Graphify on 57 (28.22%). Mean rendered token counts including negatives were 1,721 for text-first, 1,471 with recovery, 469 for the original anchor strategy, 994 for lexical and 1,698 for standalone Graphify. A good trace or an exact symbol can justify a structural request. When the location is unreliable, start with distinctive identifiers. Search candidates are unverified. The 46 negative cases still returned candidates. This sample was used to develop the text recovery policy, so it is unsuitable for a held-out performance claim. The old graph control varied between runs on 18 budgeted records. Both recorded runs remain available.

## Client verification at 2937f70

[Four installed builds](clients.json) read disposable project settings under temporary homes on macOS, with network access denied. Each used the installed FireLens wheel for the CLI trial. The preview, explicit apply, repeat install and removal passed. Codex detected an enabled server in the trusted fixture. Claude Code detected the project server and requested normal approval. Pi reported the project skill through its local command list. OpenCode connected to the server. The first OpenCode check showed that the client adds a standard schema field to new files. Writing that header on creation made removal reversible without touching other entries. The script does not open a chat, submit a prompt or grant access to a personal account.

## Retrieval recheck at a2e23cb

The run recorded in `77e64b5` repeated the comparison after correcting false edges from shadowed imports and overloaded methods. All 228 source digests and all 5,724 observed target rankings matched the previous recovery run. Counts of complete files in budget differed on 15 legacy graph responses and two context responses. Even a fixed-length reference can change the encoded length and clipping point. Status and abstention were unchanged.

The [abstention check](abstention.json) projects a more selective text rule onto the recorded responses. Requiring a whole identifier or two co-occurring words would reject nine of the 46 negatives. It would also suppress eight positive responses, four of which had a correct top-three citation. The other 37 negatives already had that much lexical overlap. We kept weak candidates explicitly uncertain and did not adopt this filter. The measurements are from a development sample, with no held-out efficacy claim.

## Public retrieval on separate repositories at f98f43f

We froze the application at `6f4df29` and [declared the split and primary comparison](../README.md#separate-repository-sample) in `f98f43f` before inspecting any predictions from the new repositories. The commits differ only in benchmark code, instructions and tests. This check predates the later test-framework improvements. No tuning used its predictions.

The development rerun recorded in `6e221d8` matched all 228 source digests from the preceding run. Six target rankings out of 5,724 changed, all for `gin-gonic/gin` trace `8b885a7768cf6d48`. The frame strategy moved from rank two to three at each budget after the debug ranking and neighbor-limit changes. Recovery lost that target at 1,000 and moved from rank two to three at 2,000 and 4,000. Text-first hit@3 and abstentions were unchanged.

The [separate run](disjoint/ARB.md) excluded all 14 earlier repositories, including different commits from each. It covered 85 questions, 61 release snapshots and 39 distinct repository and commit pairs across eight other projects. All 1,959 observations fit their measured 1K, 2K or 4K limits, as did all development responses. The following counts use the preselected 2K ceiling.

| Sample | Text-first hit@3 | Lexical hit@3 | Graphify hit@3 | Frame hit@3 | Recovery hit@3 | Text-first correct abstentions |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | 96/202 | 87/202 | 57/202 | 12/202 | 95/202 | 0/46 |
| Separate projects | 25/68 | 20/68 | 7/68 | 5/68 | 26/68 | 0/17 |

Of the 68 positives, 41 came from etcd and 16 from Diffusers. All five extra top-three hits over lexical search came from those two repositories. Standalone Graphify found one target missed by text-first and both missed 42. A [post-run filter audit](disjoint/abstention.json) would reject only one of 17 negatives. Use weak matches to guide further inspection. They cannot establish that the requested behavior exists. These restricted file retrieval checks do not establish an agent success rate or total token savings.

## Release retrieval checks at `1df24e1`

The earlier check at `6c4c2b3`, recorded in `f84cf8b`, matched the five input archives, all 228 snapshot hashes and all 248 questions in `6e221d8`. Recovery at 2K for Tokio edit `82d1a5bc35306516` kept positions 3 and 10 but lost the target at 11. The response cited ten eligible files instead of eleven. This was the only difference in target ranks.

The [latest development rerun](ARB.md) matched the same inputs. All 5,724 [observations](arb.jsonl) fit their encoded ceilings. Every target position, status and abstention matched `f84cf8b`. Encoded lengths changed in 1,799 observations and the number of complete citations changed in 14. A fixed byte length for opaque references can still yield different token counts. The [negative-case tradeoff](abstention.json) remained the same. The separate repository results above remain frozen at their original revision.

Navigation now includes annotation-aware Java and Rust tests and imported JavaScript and TypeScript test callbacks. Disabled tests, ambiguous receivers and shadowed bindings have dedicated checks. See [the provider comparison](PROVIDER.md) for the archived application and [the feature grid](LANGUAGES.md) for language limits.

### Scripted retrieval and transport checks

The [offline replay](replay-release.json) and [installed pilot lookups](pilot-transport.json) ran at `1df24e1`. All per-request evidence checks had the same outcomes as in `f84cf8b`. The replay randomized arm order over three repetitions of 15 scenarios. A count means that the fixed requests exposed the expected evidence. Encoded volumes include failed scenarios and use o200k_base.

| Arm | Evidence present | Payload tokens | Extra MCP tool list | Extra instructions |
| --- | ---: | ---: | ---: | ---: |
| A · native script | 30/45 | 6,381 | 0 | 0 |
| B · basic retrieval | 36/45 | 12,463 | 328 | 17 |
| C · task presets | 45/45 | 15,817 | 484 | 17 |
| D · presets with receipts | 45/45 | 14,769 | 484 | 17 |
| G · upstream graph | 15/45 | 5,028 | 126 | 0 |

C and D delivered 8,073 and 6,222 encoded tokens respectively over three long sessions. On the remaining cases C delivered 7,744 and D delivered 8,547. Receipt overhead makes D a poor default for brief lookups. The discovery figures count one serialization, separate from the payloads. Client formatting, user prompts, receipt arguments, model responses and subsequent native tool use could all change the outcome. The 42 calibration samples also illustrate estimation error. A Ruby sample estimated at 11 tokens encoded to 15.

All 15 requests across the 12 pilot scenarios gave equivalent CLI and MCP evidence and passed the scripted source and relationship checks. The largest response was 1,312 estimated tokens under a 1,600 estimate limit. The [paired pilot](../README.md#paired-agent-trials) needs an authorized harness, model, repositories and budget before any live run. These scripted observations cannot measure model task success or total usage.

## Release latency and resource use

[macOS measurements](performance-release.json) used the installed wheel built at `e52fc56`. The [Linux ARM64 run](performance-linux-arm64.json) used `20831d4`, including the revised check for inactive Linux tunnel devices. Both have the application from `6c4c2b3` and ran on one Apple M4 Max host. macOS denied networking to the timed processes. Linux ran in Docker with `--network none --cpus 2 --memory 1g` and only loopback up before and after the measurement. Other offline checks were running on the host. This is a constrained VM comparison on a single machine.

The [timing runner](../performance.py) generated 1,000 Python files, 236,025 source bytes, 1,850 symbols and 3,000 edges in each environment. The two source digests match. The request for `pkg_000.pricing.discount` used the refactor preset with a 1,600-token estimate limit. Each warm series has 40 samples. The in-process timings follow three warmups. The CLI and MCP checks used one shared warm index and required identical output for every observation. The service ran independently with a separate data directory and a one-line edit. All query timings include reconciliation.

| Measurement | macOS ARM64 | Linux ARM64 |
| --- | ---: | ---: |
| First installed CLI result including index | 3,731 ms | 2,874 ms |
| Sampled peak process tree RSS during first CLI call | 213.2 MiB | 135.8 MiB |
| MCP initialization on warm index | 1,032 ms | 657 ms |
| Warm MCP round trip, median / p95 | 36.1 / 40.1 ms | 27.9 / 29.9 ms |
| Warm index with new CLI process, median / p95 | 161.6 / 172.1 ms | 143.1 / 155.1 ms |
| In-process query, median / p95 | 37.8 / 40.3 ms | 21.2 / 25.8 ms |
| Content reconciliation within service, median / p95 | 36.6 / 39.1 ms | 20.0 / 23.7 ms |
| In-process initial index | 2,396 ms | 2,792 ms |
| Unchanged index check | 38.0 ms | 21.7 ms |
| Rebuild after one Python edit | 1,631 ms | 1,976 ms |
| Sampled peak process tree RSS across the service run | 147.8 MiB | 146.0 MiB |

The service and persistent MCP measurements met the 100 ms p95 target. The fresh CLI process exceeded it on both systems. The 551-byte response is small. Reconciliation reads every eligible file and may cost substantially more on larger trees. Sampling RSS at about 50 ms intervals can miss short peaks and count shared pages twice.

### Edit and storage tradeoff

The [five matched pairs](refresh-comparison.json) used Git archives of `dccdc0b` and `6c4c2b3` with identical locked default dependencies on the same Mac. Run `python -m benchmarks.performance --deny-network --samples 3` once in each archive per pair, alternating the order between pairs and starting with `dccdc0b`. Every run starts with a clean index. The older revision did not report a cache hit counter. The new one reused 999 Python AST entries each time and resolved links against all current files.

| Median or fixed size | Before AST reuse | With AST reuse |
| --- | ---: | ---: |
| Initial index | 2,237 ms | 2,358 ms |
| One-file refresh | 2,208 ms | 1,653 ms |
| SQLite bytes | 2,879,488 | 3,739,648 |
| Sampled peak process tree RSS | 143.5 MiB | 148.2 MiB |

On this small-file workload median edit time fell 25.1%, median initial indexing time rose 5.4%, and the database grew 29.9%. These results do not predict the hit rate for mixed-language edits, moves or large files. Reuse of parsing work is independent of the experimental response receipts.

## M6 client and distribution checks

The [package verifier](../package_smoke.py) exercised FireLens 2.0.0 built at `1df24e1`. We pinned the wheel timestamp to the last commit affecting its contents. The [offline rebuild](../README.md#distribution-and-client-checks) from the resulting source distribution produced a byte-identical wheel. All four checks used the same wheel and source archive. Each JSON file includes the measured artifact hashes, installed versions, declared licenses and timings by installation method. Subsequent changes to documentation, tests and reports can change package digests. The checks used CPython 3.14.3 and local dependency wheels, with networking denied after setup.

| Platform and verifier | Install methods passed | Installed wheel files | First query on four files |
| --- | ---: | ---: | ---: |
| [macOS ARM64 · uv 0.9.30](install-macos.json) | 3/3 | 152.1 MiB | 1.48 s |
| [macOS ARM64 · pip 26.3.1](install-macos-pip.json) | 3/3 | 152.0 MiB | 1.33 s |
| [Linux ARM64 VM · uv 0.9.30](install-linux-arm64.json) | 3/3 | 195.8 MiB | 1.12 s |
| [Linux x86-64 emulated · pip 25.3](install-linux-amd64.json) | 3/3 | 202.0 MiB | 12.58 s |

Each installer exercised a wheel, a source distribution and the extracted source directory under separate temporary homes. Each install included 64 distributions. The sizes sum installed files with dependencies. All passed help, status, index, search, first context, forced expansion, CLI/MCP equality, notice checks, source-tree cleanliness and uninstall. The wheel contains 52 application files plus package metadata and notices. Benchmarks and tests ship in the source distribution. No wheel was published. Under x86-64 emulation uv faulted before running the tests, so that environment used pip and a wheelhouse with locked runtime hashes. Its elapsed times include emulation and cannot be used to estimate native x86-64 performance.

[Client discovery](clients.json) reproduced with the installed wheel in disposable projects and homes. Codex 0.179.0 listed the enabled server, Claude Code 2.1.352 required normal project approval, Pi 0.84.2 found the CLI skill and OpenCode 1.15.11 connected to stdio. All four CLI trials, previews, repeat installations and removals passed. Real client settings were left alone.

### Parallel worktree checks at 70dcf59

The [installed CLI stress check](../worktree_smoke.py) starts from identical source bytes on two branches of one synthetic Git repository. It shares a data directory, exchanges parents and references, changes one branch and reopens the original handles. A foreign reference must be stale. A foreign receipt must deliver full source even for identical code. Each completed request that issues a receipt must get a distinct one.

Eight concurrent processes verified 64 results on [macOS](worktrees-macos.json) and another 64 on [Linux ARM64](worktrees-linux-arm64.json). Each run also observed four temporary `unavailable` responses during the edit. All eight refusals contained no source or receipt and the requests succeeded on retry. The [emulated x86-64 check](worktrees-linux-amd64.json) used four processes and verified 32 results with no refusals. The CLI does not silently retry. During a competing refresh, callers can retry or use native file tools.

### Language coverage by installation

The [default grid](LANGUAGES-DEFAULT.md) and [extended grid](LANGUAGES.md) use the same 40 format fixtures. The extension set includes JSX, TSX, component templates and configuration formats. Counts refer to the source examples in the matrix. A tested declaration range implies neither a resolved call nor a verified runtime test.

| Platform | Default ranges | Ranges with `languages` and `pascal` |
| --- | ---: | ---: |
| macOS ARM64 | [33/40](languages-default.json) | [40/40](languages.json) |
| Linux ARM64 | [33/40](languages-default-linux-arm64.json) | [39/40](languages-linux-arm64.json) |
| Linux x86-64 under emulation | [33/40](languages-default-linux-amd64.json) | [40/40](languages-linux-amd64.json) |

The default checks ran at `20831d4` and the optional grammar checks at `e52fc56` with the same application, fixture generator and matrix runner. The seven partial default ranges were R, Terraform, Erlang, OCaml, VB.NET, Solidity and Pascal. The default Pascal check found a name without a complete range. The extended Linux ARM64 environment lacks a VB.NET wheel. The optional Pascal package declares AGPL-3.0-only. See [the grammar inventory](../../THIRD_PARTY.md).

All 40 fixtures matched clean builds on incremental checks in each configuration. Valid UTF-8 with deliberately broken syntax cleared stale declarations in every fixture with a supported grammar. With all optional wheels on macOS and emulated x86-64, 32 rows verified direct calls and their test paths. The implicit Fortran function remained ambiguous, three component formats had no direct-call grade and four formats use other relations. The public smoke set consisted of 97 files in 32 independent source samples. It yielded 137 ranges and nine parser warnings by default, or 139 ranges and six warnings with extras. No source sample was executed.

## Release handoff at 1df24e1

Local branch `feat/graphify-retrieval` started at `7a8b1db`. The last application change limits Git review warnings to the requested file or directory while keeping callers and tests from the whole authorized snapshot. The earlier timing and retrieval reports identify their measured revisions. The two application files changed since `6c4c2b3` are `app/indexing/git_snapshot.py` and `app/search/review.py`.

### Fresh checkout

The [installation guide](../../README.md#try-it-from-this-checkout) uses `uv tool install --python 3.14 .`. The installed wheel checked on a clean export of `1df24e1` used Graphify 0.9.130 and indexed 138 files, 970 symbols and 4,316 edges. It ignored 109 invalid or external nodes and retained 7,541 unresolved facts. These diagnostics reflect graph coverage. They cannot be interpreted as a measured error rate.

```sh
firelens context --symbol SQLiteIndexStore.promote --task refactor --budget 800
```

The complete plain response used 2,335 bytes including the newline. The following excerpt shortens names and omits the references and cursor.

```text
partial
definition app/storage/database.py:473-507 SQLiteIndexStore.promote [signature]
caller app/indexing/indexer.py:113 index_to_sqlite inferred
  index_to_sqlite → SQLiteIndexStore.promote
test tests/test_v5_store.py:45-57 GenerationTests.test_migration_leaves_legacy_database_untouched inferred
  GenerationTests.test_migration_leaves_legacy_database_untouched → GenerationTests.build → SQLiteIndexStore.promote
```

The method signature, caller and indirect test fit the first page. The test reference reopened its implementation. The [demo runner](../demo.py) also reproduced both the [recording](../media/migration.cast) and [GIF](../media/migration.gif) byte for byte using a separate fixture from `7a8b1db`.

In a disposable Git copy of the new checkout we gave the temporary database filename at `app/storage/database.py:487` two different staged and unstaged values. Each review returned its own version and the call at `app/indexing/indexer.py:113`. Before the fix, the scoped worktree view also counted 58 unrelated paths outside review and marked the result partial. The new scoped results omit that warning. Staging the deletion of `promote` and restoring the working file still produced a deleted symbol, a prior caller and a working HEAD implementation reference. The [regression tests](../../tests/test_review.py) also verify the warning count for a directory and for an individual skipped file.

### Final verification

The checkout query above also ran through the real stdio server on the same index. All 43 repeated responses matched the command-line rendering including the continuation cursor. Both transports matched for the next page, the forced test expansion, a 128-token request, a line-based caller lookup, a module outline and a path-restricted lexical query. The [pilot checks](pilot-transport.json), [client checks](clients.json) and both macOS language matrices reproduced their recorded outputs.

A separate mutation check exercised 100 generated Python modules and one TypeScript file. It changed import aliases, package exports, signatures, line endings, test bodies and syntax, added and removed files and replaced valid source with malformed bytes. Across 44 edits, incremental and clean builds agreed on logical table digests and 176 pages of evidence. Cursor signatures were checked separately because they bind to different index generations. Presenting a fresh-build cursor to its incremental counterpart returned `stale`. The [incremental regression tests](../../tests/test_incremental_parity.py) exercise these invariants on smaller inputs.

Use the [reproduction guide](../README.md) for installation, network isolation and inputs. The main suite command is `python -m unittest discover -s tests -v` in each environment. The extended configuration enables `languages` and `pascal`. Network access was denied using the macOS sandbox or Docker's `--network none`. All ran on CPython 3.14.3.

| Platform | Default | Extended |
| --- | ---: | ---: |
| macOS ARM64 with locked dependencies | 250 passed in 97.7 s | 250 passed in 102.5 s |
| Linux ARM64 VM | 250 passed in 208.1 s | 250 passed in 205.8 s |
| Linux x86-64 under emulation | 250 passed in 2,168.0 s | 250 passed in 2,279.3 s |

The Linux installations used hash-checked local wheels. A separate clean Git archive on macOS ran the CI sequence through uv offline. Both 250-test suites passed, as did the four-worker worktree check and the optional Streamlit smoke test. These are local runs. No remote workflow was dispatched.

The offline distribution check compared the 52 application files against Git, verified every entry in the wheel record, checked installed dependency compatibility and rebuilt the same wheel from the source archive. The verified wheel SHA-256 is `a16b2fd20253187b7969a55d191adcb7621ecf553734155bb5cf6fd8d145687b`. Later evidence-only commits change the source archive because it includes this report. Use the checksums accompanying the local build for the exact files.

### Remaining evaluation and release decisions

Static paths can miss or misattribute runtime calls. Keep unsupported language features explicit, treat broad lexical matches as candidates and keep receipts disabled by default. CLI startup is above the warm latency target. The package is a local candidate. No user client registration, push or publication was performed.

The next evaluation step is an authorized [paired pilot](../README.md#paired-agent-trials) with the harness build, model, permissions, source list and usage limits pinned before the first attempt. The default plan has 180 attempts. No live agent task, provider usage, monetary saving or broad correctness claim is included here. A public release remains the owner's decision.
