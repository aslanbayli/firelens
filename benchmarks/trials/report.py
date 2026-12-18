"""Opt-in HTML report with no external assets, private identifiers, scripts or raw logs."""

from html import escape

from benchmarks.trials.accounting import (
    ESTIMATE,
    INPUT,
    OUTPUT,
    READ,
    REASONING,
    TOTAL,
    WRITE,
)


def number(value):
    return "—" if value is None else f"{value:,.1f}".removesuffix(".0")


def percent(value):
    return "—" if value is None else f"{value:.1%}"


def interval(bounds, fmt):
    if bounds is None:
        return "No interval"
    return f"{fmt(bounds[0])} to {fmt(bounds[1])}"


def table(headers, rows):
    head = "".join(f"<th scope=col>{escape(str(label))}</th>" for label in headers)
    body = []
    for row in rows:
        cells = "".join(f"<td>{escape(str(value))}</td>" for value in row[1:])
        body.append(f"<tr><th scope=row>{escape(str(row[0]))}</th>{cells}</tr>")
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def render(report):
    arms = report["arms"]
    coverage = (
        "Every planned attempt and pinned setting matched."
        if report.get("plan_verified")
        else "No schedule supplied. Missing attempts across all arms cannot be detected."
    )
    max_value = max([a["tokens_per_success"] or 0 for a in arms.values()] + [1])
    bars = []
    outcomes = []
    traffic = []
    usage = []
    for name, arm in arms.items():
        value = arm["tokens_per_success"]
        width = 100 * value / max_value if value is not None else 0
        bars.append(
            f'<div class="bar"><strong>{escape(name)}</strong><div class="track"><div style="width:{width:.2f}%"></div></div><b>{number(value)}</b></div>'
        )
        outcomes.append(
            (
                name,
                arm["attempts"],
                arm["successes"],
                percent(arm["success_rate"]),
                number(arm[TOTAL]),
                arm["missing_usage"],
                number(arm["elapsed_ms_including_index"]),
                number(arm["index_ms"]),
                number(arm["peak_rss_mib"]),
            )
        )
        traffic.append(
            (
                name,
                number(arm["tool_calls"]),
                number(arm["firelens_calls"]),
                number(arm["used_firelens"]),
                number(arm["graphify_calls"]),
                number(arm["used_graphify"]),
                number(arm["schema_tokens"]),
                number(arm[ESTIMATE]),
                number(arm["stale_results"]),
                number(arm["unsupported_claims"]),
            )
        )
        usage.append(
            (
                name,
                number(arm["unique_model_calls"]),
                number(arm[INPUT]),
                number(arm["fresh_input"]),
                number(arm[READ]),
                number(arm[WRITE]),
                number(arm[OUTPUT]),
                number(arm[REASONING]),
            )
        )
    pairs = []
    joint = []
    for name, row in report["comparisons"].items():
        if not row["paired"]:
            pairs.append(
                (name, f"{row['unmatched']} unmatched", "—", "—", "—", "—", "—")
            )
            continue
        pairs.append(
            (
                name,
                row["pairs"],
                len(row["new_failures"]),
                percent(row["pass_rate_difference"]),
                interval(row["ci95"]["pass_rate_difference"], percent),
                percent(row["relative_saving"]),
                interval(row["ci95"]["relative_saving"], percent),
            )
        )
        joint.append(
            (
                name,
                row["joint_successes"],
                number(row["joint_success_mean_token_difference"]),
                interval(row["ci95"]["joint_success_mean_token_difference"], number),
                percent(row["one_file_median_overhead"]),
            )
        )
    per_repo = [
        (
            alias,
            name,
            arm["attempts"],
            arm["successes"],
            number(arm["tokens_per_success"]),
        )
        for alias, group in report["repositories"].items()
        for name, arm in group["arms"].items()
    ]
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>FireLens paired evaluation</title><style>
body{{max-width:72rem;margin:3rem auto;padding:0 1.5rem;font:16px/1.55 system-ui;color:#202f3a;background:#f7faf9}}
h1,h2{{letter-spacing:-.025em;line-height:1.15}}h1{{font-size:2.4rem}}h2{{margin-top:2em}}
p{{max-width:78ch}}.bar{{display:grid;grid-template-columns:1rem 1fr 9rem;gap:1rem;align-items:center;margin:.7em 0}}
.bar b,td{{font-variant-numeric:tabular-nums;text-align:right}}.track{{background:#e0e9e7;border-radius:.4em}}
.track div{{height:1.15rem;background:#12675c;border-radius:.4em}}.scroll{{overflow:auto}}
table{{background:white;border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #d3dfde;padding:.8em}}
th{{text-align:left;background:#edf4f3}}td{{white-space:nowrap}}strong{{color:#145e55}}
</style><main><strong>FireLens · Local evaluation</strong>
<h1>Paired task results</h1>
<p>{escape(report["harness"])} · Group {escape(report["stratum"])} · {report["distinct_tasks"]} distinct tasks</p>
<p>{coverage}</p>
<h2>Provider tokens per successful task</h2>
<p>Totals include failed attempts and unique child calls. A dash marks missing data or an undefined ratio. Lower usage is useful only alongside task correctness.</p>
{"".join(bars)}
{table(["Arm", "Attempts", "Passed", "Pass rate", "All tokens", "Missing usage", "Median ms", "Index ms", "Peak MiB"], outcomes)}
<h2>Model usage</h2>
<p>Input includes fresh tokens, cache reads and cache writes. Output includes reasoning. Subsets are shown for inspection and counted once.</p>
{table(["Arm", "Calls", "Input", "Fresh", "Read", "Write", "Output", "Reasoning"], usage)}
<h2>Paired differences</h2>
<p>Success differences are absolute. Relative savings compare total tokens per success. Intervals resample whole tasks with all repeats together. Small pilots cannot establish parity.</p>
{table(["Pair", "Attempts", "New failures", "Success Δ", "95% interval", "Saving", "95% interval"], pairs)}
<h2>Joint successes and simple tasks</h2>
<p>The token difference averages candidate minus baseline on attempts where both passed. One-file overhead is the median relative token change across all matched one-file controls.</p>
{table(["Pair", "Both passed", "Mean token Δ", "95% interval", "One-file overhead"], joint)}
<h2>Tool adoption and context volume</h2>
<p>Adoption counts attempts with a direct tool call. Graphify calls exclude internal FireLens indexing. Schema and FireLens payload estimates are separate from reported model usage.</p>
{table(["Arm", "Tools", "FireLens", "Adoption", "Graphify", "Adoption", "Schema", "Est. payload", "Stale", "Unsupported"], traffic)}
<h2>Repository breakdown</h2>
{table(["Repository ID", "Arm", "Attempts", "Passed", "Tokens per success"], per_repo)}
</main></html>"""
