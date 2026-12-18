# FireLens 1.0.0 control

Run from a clean archive so local settings and unrelated source files cannot affect the measurements. Use a Python 3.14 environment containing the v4 locked dependencies. The original historical CSV and scripts are external inputs retained unmodified in the supplied brief.

```sh
project=$PWD
control=$(mktemp -d)
git archive 7a8b1db | tar -x -C "$control"
cd "$control"
uv sync --frozen
export HF_HUB_OFFLINE=1
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python "$project/benchmarks/baseline_v4.py"
.venv/bin/python "$PROBE/probe.py" "$control/../new-probe-results"
.venv/bin/python "$project/benchmarks/observations.py" "$control/../new-probe-results/pairs.csv"
```

The original suite ran 168 tests in 3.101 s on macOS arm64, with the Mojo library test skipped. The eight-module probe passed all 80 tests. The repeat observed 314 application symbols and 5,280 pairs. The supplied control had 315 and 5,297. Both returned a correct test in the first three suggestions for 70 symbols using literals and 121 with two hops. These are static discovery metrics on positive examples.

[Raw local measurements](v4.json) use the preinstalled 3.14.3 environment, a disposable data directory, and the same eight-dimensional fake embedder as the probe. The 30 warm requests per fixture use exact mode. Peak memory covers this process across all five cases. No model inference was measured.

The Python fixture has both calls in the two-hop path. Neither the typed receiver at runtime.py line 8 nor the real FireLensRuntime.index_repository wrapper resolves to the service method. The dynamic call must remain unresolved. V4 indexes no TypeScript files, drops both oversized exact results, and requires an explicit refresh after renames. It has no task, diff, receipt, or expansion interface.
