"""Opt-in Pi and OpenCode trials on generated source, using the same OpenRouter model."""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from benchmarks.clients import command, isolated_env
from benchmarks.fixtures.discovery import create
from benchmarks.trials.live import ROOT, RULES, attempt, schedule

MODEL = "openai/gpt-4.1-mini"
TASKS = [
    {
        "id": "rounding",
        "question": "Who calls payout_round_amount? Show the rounding calculation and the test that checks it for 12 and 13. Explain their expected results.",
        "oracle": "estimate at billing/quotes.py:4-5, integer half-step arithmetic at 57-59, test_payout_threshold in tests/test_billing.py with 12 -> 0 and 13 -> 25, and relevant citations.",
    },
    {
        "id": "one-file",
        "question": "In billing/config.py what type and default are specified for payout_round_step?",
        "oracle": "int and 25 at billing/config.py:2.",
    },
]


def prepare(client, exe, env):
    model = "openrouter/" + MODEL
    if client == "pi":
        home = Path(env["PI_CODING_AGENT_DIR"])
        home.mkdir(parents=True, exist_ok=True)
        provider = {"modelOverrides": {MODEL: {"maxTokens": 2048}}}
        (home / "models.json").write_text(
            json.dumps({"providers": {"openrouter": provider}})
        )
        return [
            exe,
            "--offline",
            "--no-session",
            "--approve",
            "--mode",
            "json",
            "--print",
            "--model",
            model,
            "--tools",
            "read,grep,find,ls,mcp__firelens__*",
        ]
    permissions = {
        name: "allow" for name in ("read", "list", "glob", "grep", "firelens_*")
    }
    env["OPENCODE_EXPERIMENTAL_OUTPUT_TOKEN_MAX"] = "2048"
    env["OPENCODE_CONFIG_CONTENT"] = json.dumps(
        {"permission": {"*": "deny", **permissions}, "share": "disabled"}
    )
    return [exe, "run", "--format", "json", "--title", "fixture", "--model", model]


def summarize(client, events):
    calls, successes, answer = [], 0, ""
    total = 0 if client == "pi" else None
    for _, event in events:
        kind = event["type"]
        if client == "pi" and kind == "message_end":
            message = event["message"]
            if message["role"] == "assistant":
                total += message["usage"]["totalTokens"]
                if message["stopReason"] == "stop":
                    answer = "".join(p.get("text", "") for p in message["content"])
        if client == "opencode" and kind == "text":
            answer = event["part"]["text"]
        if kind == "tool_execution_end":
            tool = event["toolName"]
            ok = not event["isError"]
        elif kind == "tool_use":
            tool = event["part"]["tool"]
            ok = event["part"]["state"]["status"] == "completed"
        else:
            continue
        mcp = tool.endswith("firelens_context")
        calls.append(mcp)
        successes += int(mcp and ok)
    return {
        "answered": bool(answer),
        "tool_turns": len(calls),
        "native_calls": len(calls) - sum(calls),
        "mcp_calls": sum(calls),
        "mcp_successes": successes,
        "total": total,
    }, answer


async def trial(client, exe, row, question, prefix):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        root = create(folder / "project")
        bin_dir = Path(sys.executable).parent
        env = isolated_env(folder, bin_dir)

        def cli(*args):
            return command([str(bin_dir / "firelens"), *args], root, env)

        if row["arm"] == "auto":
            if client == "pi":
                cli("client", "install", client, "--mode", "mcp", "--apply")
            cli("client", "install", client, "--mode", "auto", "--apply")
        cli("index", str(root))
        args = prepare(client, exe, env)
        env["OPENROUTER_API_KEY"] = os.environ["OPENROUTER_API_KEY"]
        events, status, seconds = await attempt(
            [*args, question + "\n\n" + RULES], root, prefix, 100, env=env
        )
        metrics, answer = summarize(client, events)
        if client == "opencode" and events and events[0][1].get("sessionID"):
            # The stream can omit step_finish on the last text turn.
            session = events[0][1]["sessionID"]
            try:
                data = json.loads(
                    command([exe, "export", session, "--pure"], root, env)
                )
                metrics["total"] = export_total(data)
            except RuntimeError, subprocess.TimeoutExpired, ValueError:
                # Preserve the attempt even if this client did not report usage.
                metrics["total"] = None
        if answer:
            prefix.with_suffix(".txt").write_text(answer)
        elif status == "completed":
            status = "error"
        return dict(status=status, seconds=seconds, **metrics)


def export_total(data):
    messages = [
        m["info"] for m in data.get("messages", []) if m["info"]["role"] == "assistant"
    ]
    if not messages or any(not m.get("tokens", {}).get("total") for m in messages):
        return None
    return sum(m["tokens"]["total"] for m in messages)


async def run(opts, plan):
    out = opts.output.resolve()
    if out.is_relative_to(ROOT) or not os.environ.get("OPENROUTER_API_KEY"):
        raise ValueError(
            "Set OPENROUTER_API_KEY and use a private directory outside the checkout"
        )
    exe = shutil.which(opts.client)
    if not exe or not shutil.which("rg"):
        raise RuntimeError("Install the client and ripgrep first")
    version = subprocess.check_output([exe, "--version"], text=True).strip()
    if opts.client == "opencode" and not version.startswith("1."):
        raise ValueError("This live adapter uses the OpenCode v1 permission model")
    out.mkdir(mode=0o700)
    meta = dict(
        client=opts.client,
        version=version,
        model=MODEL,
        tasks=TASKS,
        seed=opts.seed,
        plan=plan,
    )
    (out / "plan.json").write_text(json.dumps(meta, indent=2))
    questions = {t["id"]: t["question"] for t in TASKS}
    with (out / "attempts.jsonl").open("x") as records:
        for i, row in enumerate(plan):
            result = await trial(
                opts.client, exe, row, questions[row["id"]], out / f"trial-{i:03}"
            )
            record = dict(trial=i, **row, **result)
            print(json.dumps(record), file=records, flush=True)
            print(record, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", choices=["pi", "opencode"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=7342)
    parser.add_argument(
        "--run",
        action="store_true",
        help="Send synthetic tasks to OpenRouter and consume account usage",
    )
    args = parser.parse_args()
    plan = schedule(TASKS, 2, args.seed, first=False, auto=True)
    if args.run:
        asyncio.run(run(args, plan))
    else:
        print(json.dumps(plan, indent=2))
