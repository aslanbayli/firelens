"""Bounded stdin and fixed output templates for prompt hooks and extensions."""

import argparse
import json
import os
import sys
from pathlib import Path

from app.core.routing import Decision, decide
from app.interfaces.harnesses import HARNESSES, Harness
from app.storage.paths import default_data_directory, default_database_path

MAX_INPUT = 256 * 1024
MAX_PROMPT = 16_384


def hint(choice: Decision, spec: Harness, *, mcp: bool, cli: bool) -> str:
    """Never copy user text or repository content into a privileged instruction."""
    if not choice.task:
        return ""
    if choice.include:
        anchor = "symbol or at=path:line"
    elif choice.intent == "changes":
        anchor = "diff=staged or diff=worktree"
    elif choice.intent == "trace":
        anchor = "at=path:line"
    else:
        anchor = "a short query or exact symbol"
    if mcp:
        options = json.dumps(choice.data()["strategy"], separators=(",", ":"))
    else:
        options = f"--task {choice.task}"
        if choice.include:
            options += " --include " + ",".join(choice.include)
    tool = (
        f"the FireLens MCP tool {spec.tool_name}" if mcp else "the firelens context CLI"
    )
    if mcp and cli:
        tool += " or the firelens context CLI"
    discover = (
        "If deferred, load it with ToolSearch. " if mcp and spec.deferred_tools else ""
    )
    return (
        f"Use {tool} for the first lookup. {discover}Supply {anchor} with {options}. "
        "Cite numbered lines directly. Use native tools for gaps, uncertain links or fallback."
    )


def cached(cwd: str | None) -> bool | None:
    # Presence is only a cost hint. Retrieval always verifies the actual source.
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        return None
    data = os.getenv("FIRELENS_DATA_DIR") or default_data_directory()
    return default_database_path(cwd, Path(data).expanduser()).is_file()


def route(payload: dict, client: str | None, as_json: bool):
    if not isinstance(payload, dict):
        raise ValueError
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT:
        raise ValueError
    spec = HARNESSES.get(client)
    if spec and payload.get("hook_event_name", spec.event) != spec.event:
        raise ValueError
    caps = payload.get("capabilities", {})
    indexed = payload.get("index_available")
    if not isinstance(caps, dict) or any(type(v) is not bool for v in caps.values()):
        raise ValueError
    if indexed is not None and type(indexed) is not bool:
        raise ValueError
    if indexed is None:
        indexed = cached(payload.get("cwd"))
    cli = caps.get("cli", bool(spec and spec.default_mode == "skill"))
    mcp = caps.get("mcp", True)
    choice = decide(prompt, indexed=indexed, available=mcp or cli)
    if as_json or not spec:
        return choice.data()
    if spec.routing == "rule" or not caps.get("context_injection", True):
        return None
    text = hint(choice, spec, mcp=mcp, cli=cli)
    if spec.event:
        if not text:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": spec.event,
                "additionalContext": text,
            }
        }
    return text


def run(arguments) -> int:
    parser = argparse.ArgumentParser(
        prog="firelens route",
        description="Choose a first lookup from a JSON prompt on stdin.",
    )
    parser.add_argument(
        "--client", choices=HARNESSES, help="Emit this harness's hook response"
    )
    parser.add_argument(
        "--json", action="store_true", help="Show the portable decision instead"
    )
    args = parser.parse_args(arguments)
    try:
        raw = getattr(sys.stdin, "buffer", sys.stdin).read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise ValueError
        result = route(json.loads(raw), args.client, args.json)
    except OSError, ValueError, RecursionError, RuntimeError:
        if not args.client or args.json:
            print(
                "firelens: expected bounded JSON with a nonempty prompt",
                file=sys.stderr,
            )
            return 2
        # Invalid or oversized hook input must never block an agent turn.
        result = {} if HARNESSES[args.client].event else None
    if isinstance(result, dict):
        print(json.dumps(result, separators=(",", ":")))
    elif result:
        print(result)
    return 0
