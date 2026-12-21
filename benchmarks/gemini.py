"""Check Gemini CLI prompt delivery and tool execution with a loopback provider.

Run with python -m benchmarks.gemini --bin-dir .venv/bin. A fixed rule chooses
the advertised tool. This smoke test measures integration only.
"""

import argparse
import json
import shutil
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from benchmarks.clients import command, isolated_env
from benchmarks.extensions import LOCAL, STRUCTURAL
from benchmarks.fixtures.repository import create


def tool_call(request, hint):
    tools = {
        item["name"]
        for group in request["tools"]
        for item in group.get("functionDeclarations", [])
    }
    parts = request["contents"][-1]["parts"]
    if any(hint in part.get("text", "") for part in parts):
        name = next((t for t in tools if t.endswith("firelens_context")), None)
        args = {
            "symbol": "pricing.discount",
            "task": "locate",
            "include": ["definition", "callers"],
        }
    else:
        name, args = "read_file", {"file_path": "pricing.py"}
    return {"name": name, "args": args} if name in tools else None


class ScriptedGemini(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append(request)
        part = {"text": "Done"}
        if len(self.server.calls) == 1 and (
            call := tool_call(request, self.server.hint)
        ):
            part = {"functionCall": call}
        candidate = {
            "content": {"role": "model", "parts": [part]},
            "finishReason": "STOP",
            "index": 0,
        }
        response = json.dumps({"candidates": [candidate]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(f"data: {response}\n\n".encode())


def trial(server, run, exe, prompt):
    server.calls = []
    run(exe, "--model", "gemini-2.5-flash", "--prompt", prompt)
    if len(server.calls) != 2:
        raise RuntimeError(
            f"Expected a tool round trip, got {len(server.calls)} requests"
        )
    initial, followup = server.calls
    structural = prompt == STRUCTURAL
    texts = [p.get("text", "") for p in initial["contents"][-1]["parts"]]
    hooks = [text for text in texts if "<hook_context>" in text]
    hook = f"<hook_context>{server.hint}</hook_context>"
    if prompt not in texts or hooks != ([hook] if structural else []):
        raise RuntimeError("Expected a separate hook only on the structural question")
    parts = followup["contents"][-1]["parts"]
    responses = [p["functionResponse"] for p in parts if "functionResponse" in p]
    if len(responses) != 1:
        raise RuntimeError("Expected exactly one tool response")
    result = responses[0]
    if not result["name"].endswith("firelens_context" if structural else "read_file"):
        raise RuntimeError("Unexpected tool response")
    expected = ["return total - 5"]
    if structural:
        expected.extend(["pricing.py:1-2", "checkout.py:4", "return discount(total)"])
    if any(item not in result["response"]["output"] for item in expected):
        raise RuntimeError(f"Missing fixture source from {result['name']}")
    return result["name"]


def verify(bin_dir):
    exe = shutil.which("gemini")
    if not exe:
        raise RuntimeError("Gemini CLI is not installed")
    with (
        tempfile.TemporaryDirectory() as tmp,
        HTTPServer(("127.0.0.1", 0), ScriptedGemini) as server,
    ):
        temp = Path(tmp).resolve()
        root = create(temp / "project", "python")
        env = isolated_env(temp, bin_dir)
        env.update(
            GOOGLE_GEMINI_BASE_URL=f"http://127.0.0.1:{server.server_port}",
            GEMINI_FORCE_FILE_STORAGE="true",
            GEMINI_CLI_TRUST_WORKSPACE="true",
            GEMINI_CLI_SYSTEM_SETTINGS_PATH=str(temp / "system.json"),
            GEMINI_CLI_SYSTEM_DEFAULTS_PATH=str(temp / "defaults.json"),
        )
        # Keep trust and headless approval specific to this disposable fixture.
        home = Path(env["HOME"]) / ".gemini"
        (home / "policies").mkdir(parents=True)
        settings = {
            "security": {"auth": {"useExternal": True}},
            "privacy": {"usageStatisticsEnabled": False},
            "general": {
                "enableAutoUpdate": False,
                "enableAutoUpdateNotification": False,
            },
        }
        (home / "settings.json").write_text(json.dumps(settings))
        (home / "policies/fixture.toml").write_text(
            '[[rule]]\nmcpName = "firelens"\ntoolName = "firelens_context"\n'
            'decision = "allow"\npriority = 100\n'
        )

        def run(*args, stdin=""):
            return command(args, root, env, stdin)

        version = run(exe, "--version").strip().splitlines()[0]
        cli = str(bin_dir / "firelens")
        run(cli, "client", "install", "gemini", "--mode", "auto", "--apply")
        payload = json.dumps({"prompt": STRUCTURAL, "cwd": str(root)})
        route = json.loads(run(cli, "route", "--client", "gemini", stdin=payload))
        server.hint = route["hookSpecificOutput"]["additionalContext"]
        worker = Thread(target=server.serve_forever, args=(0.05,))
        worker.start()
        try:
            mcp = trial(server, run, exe, STRUCTURAL)
            native = trial(server, run, exe, LOCAL)
        finally:
            server.shutdown()
            worker.join()
        return {
            "client": "gemini",
            "version": version,
            "structural": mcp,
            "local": native,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True)
    print(json.dumps(verify(parser.parse_args().bin_dir.resolve())))
