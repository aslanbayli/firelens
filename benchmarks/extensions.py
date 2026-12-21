"""Test installed Pi and OpenCode against a scripted loopback model, without credentials.

Run with python -m benchmarks.extensions --bin-dir .venv/bin. This verifies
extension delivery and actual tool execution. A fixed rule selects the tool.
"""

import argparse
import json
import shutil
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from benchmarks.clients import command, isolated_env
from benchmarks.fixtures.repository import create

STRUCTURAL = "Who calls pricing.discount?"
LOCAL = "Read pricing.py."


def content(request, role):
    return "\n".join(
        str(m["content"]) for m in request["messages"] if m["role"] == role
    )


def choose_tool(request, hint):
    tools = {t["function"]["name"]: t["function"] for t in request["tools"]}
    if hint in content(request, "system"):
        tool = next((t for t in tools if t.endswith("firelens_context")), None)
        return tool, {
            "symbol": "pricing.discount",
            "task": "locate",
            "include": ["definition", "callers"],
        }
    properties = tools["read"]["parameters"]["properties"]
    return "read", {"path" if "path" in properties else "filePath": "pricing.py"}


class ScriptedModel(BaseHTTPRequestHandler):
    """Return one function call, then stop after observing the client's reply."""

    timeout = 5

    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(request)
        delta = {"role": "assistant"}
        if len(self.server.calls) == 1:
            tool, args = choose_tool(request, self.server.hint)
            self.server.tool = tool
            if tool:
                function = {"name": tool, "arguments": json.dumps(args)}
                delta["tool_calls"] = [
                    {
                        "index": 0,
                        "id": "call_1",
                        "type": "function",
                        "function": function,
                    }
                ]
        reason = "tool_calls" if "tool_calls" in delta else "stop"
        if reason == "stop":
            delta["content"] = "Done"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece, finish in [(delta, None), ({}, reason)]:
            chunk = {
                "id": "mock",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "local",
                "choices": [{"index": 0, "delta": piece, "finish_reason": finish}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def configure(client, version, url, root, env):
    if client == "pi":
        agent = Path(env["PI_CODING_AGENT_DIR"])
        agent.mkdir(parents=True, exist_ok=True)
        provider = {
            "baseUrl": url,
            "api": "openai-completions",
            "apiKey": "mock",
            "models": [{"id": "local"}],
        }
        (agent / "models.json").write_text(
            json.dumps({"providers": {"fixture": provider}})
        )
        return [
            "--offline",
            "--no-session",
            "--approve",
            "--print",
            "--model",
            "fixture/local",
        ]

    args = ["run", "--model", "fixture/local", "--title", "fixture", "--format", "json"]
    settings = {"baseURL": url, "apiKey": "mock"}
    if version.startswith("2."):
        provider = {
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": settings,
            "models": {"local": {}},
        }
        config = {"providers": {"fixture": provider}, "mcp": {"servers": {}}}
        args.insert(0, "--standalone")
    else:
        provider = {
            "npm": "@ai-sdk/openai-compatible",
            "name": "fixture",
            "options": settings,
            "models": {"local": {"name": "local", "tool_call": True}},
        }
        config = {"provider": {"fixture": provider}}
    (root / "opencode.json").write_text(json.dumps(config))
    return args


def trial(server, run, args, prompt):
    server.calls = []
    server.tool = None
    run(*args, prompt)
    if len(server.calls) != 2:
        raise RuntimeError(
            f"Expected a tool round trip, got {len(server.calls)} requests"
        )
    initial, followup = server.calls
    structural = prompt == STRUCTURAL
    if content(initial, "system").count(server.hint) != int(structural):
        raise RuntimeError("Expected routing guidance only for the structural question")
    if any(server.hint in content(call, "user") for call in server.calls):
        raise RuntimeError("Routing guidance leaked into user input")
    if not server.tool or not server.tool.endswith(
        "firelens_context" if structural else "read"
    ):
        raise RuntimeError("Expected the advertised MCP tool or native read")
    evidence = content(followup, "tool")
    expected = ["return total - 5"]
    if structural:
        expected.extend(["checkout.py:4", "return discount(total)"])
    if any(item not in evidence for item in expected):
        raise RuntimeError(f"Missing fixture source from {server.tool}")
    return server.tool


def verify(client, bin_dir):
    exe = shutil.which(client)
    if not exe:
        raise RuntimeError(f"{client} is not installed")
    with (
        tempfile.TemporaryDirectory() as tmp,
        HTTPServer(("127.0.0.1", 0), ScriptedModel) as server,
    ):
        temp = Path(tmp).resolve()
        root = create(temp / "project", "python")
        env = isolated_env(temp, bin_dir)
        env.update(
            npm_config_offline="true",
            NPM_CONFIG_REGISTRY="http://127.0.0.1:1/",
            BUN_CONFIG_REGISTRY="http://127.0.0.1:1/",
        )

        def run(*args, stdin=""):
            return command(args, root, env, stdin)

        version = (
            run(exe, "--version").strip().splitlines()[0].removeprefix("opencode v")
        )
        url = f"http://127.0.0.1:{server.server_port}/v1"
        args = [exe, *configure(client, version, url, root, env)]
        cli = str(bin_dir / "firelens")
        if client == "pi":
            run(cli, "client", "install", client, "--mode", "mcp", "--apply")
        run(cli, "client", "install", client, "--mode", "auto", "--apply")
        payload = json.dumps({"prompt": STRUCTURAL, "cwd": str(root)})
        server.hint = run(cli, "route", "--client", client, stdin=payload).strip()
        if not server.hint:
            raise RuntimeError("No routing hint for the structural question")
        worker = Thread(target=server.serve_forever, args=(0.05,))
        worker.start()
        try:
            mcp = trial(server, run, args, STRUCTURAL)
            native = trial(server, run, args, LOCAL)
        finally:
            server.shutdown()
            worker.join()
        return {
            "client": client,
            "version": version,
            "structural": mcp,
            "local": native,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True)
    clients = ("pi", "opencode")
    parser.add_argument("--clients", nargs="+", choices=clients, default=clients)
    args = parser.parse_args()
    for client in args.clients:
        print(json.dumps(verify(client, args.bin_dir.resolve())), flush=True)


if __name__ == "__main__":
    main()
