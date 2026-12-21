"""Verify local project discovery in installed clients with disposable homes and no prompts."""

import argparse
import json
import os
import platform
import shlex
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from app.interfaces.client_config import CLIENTS, config_path
from app.interfaces.harnesses import HARNESSES
from benchmarks.fixtures.repository import create


def isolated_env(temp, bin_dir):
    home = temp / "home"
    for folder in (home / ".codex", temp / "tmp"):
        folder.mkdir(parents=True)
    path = [str(bin_dir)]
    if node := shutil.which("node"):
        path.append(str(Path(node).parent))
    # OpenCode otherwise tries to download ripgrep in an empty home.
    if rg := shutil.which("rg"):
        tools = temp / "tools"
        tools.mkdir()
        (tools / "rg").symlink_to(Path(rg).resolve())
        path.append(str(tools))
    return {
        "HOME": str(home),
        "PATH": os.pathsep.join([*path, os.defpath]),
        "TMPDIR": str(temp / "tmp"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_STATE_HOME": str(home / ".state"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "CODEX_HOME": str(home / ".codex"),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "PI_CODING_AGENT_DIR": str(home / ".pi/agent"),
        "PI_OFFLINE": "1",
        "PI_TELEMETRY": "0",
        "OPENCODE_DISABLE_AUTOUPDATE": "true",
        "OPENCODE_DISABLE_MODELS_FETCH": "true",
        "OPENCODE_DISABLE_DEFAULT_PLUGINS": "true",
        "npm_config_offline": "true",
        "NPM_CONFIG_REGISTRY": "http://127.0.0.1:1/",
        "BUN_CONFIG_REGISTRY": "http://127.0.0.1:1/",
        "FIRELENS_DATA_DIR": str(temp / "data"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "CI": "1",
        "NO_COLOR": "1",
        "TERM": "dumb",
        "DO_NOT_TRACK": "1",
        "DISABLE_TELEMETRY": "1",
    }


def command(args, root, env, stdin="", *, combine=False):
    with subprocess.Popen(
        args,
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if combine else subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as child:
        try:
            stdout, _ = child.communicate(stdin, timeout=40)
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        if child.returncode:
            raise RuntimeError(f"{Path(args[0]).name} returned {child.returncode}")
        return stdout


def verify_routing(client, root, env, cli):
    """Exercise exactly the command saved in our fresh project configuration."""
    spec = HARNESSES[client]
    contents = (root / spec.routing_file).read_text()
    if not spec.event:
        expected = "firelens_context" if spec.routing == "rule" else cli
        if expected not in contents:
            raise RuntimeError("Missing project routing instructions")
        return spec.routing
    handler = json.loads(contents)["hooks"][spec.event][0]["hooks"][0]
    args = shlex.split(handler["command"])
    if args != [cli, "route", "--client", client]:
        raise RuntimeError("Unexpected hook command")
    for prompt, want_hint in [
        ("Who calls discount?", True),
        ("Read pricing.py", False),
    ]:
        data = dict(prompt=prompt, cwd=str(root), hook_event_name=spec.event)
        output = json.loads(command(args, root, env, json.dumps(data)))
        response = output.get("hookSpecificOutput", {})
        if ("firelens_context" in response.get("additionalContext", "")) != want_hint:
            raise RuntimeError("Wrong prompt routing")
    return spec.event


def verify(client, bin_dir, *, auto=False):
    # The cursor editor launcher can auto-install the agent. Use its CLI directly.
    executable = "cursor-agent" if client == "cursor" else client
    exe = shutil.which(executable)
    if not exe:
        raise RuntimeError(f"{executable} is not installed")
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp).resolve()
        env = isolated_env(temp, bin_dir)
        root = create(temp / "project", "python")
        if client == "codex":
            # This trust record exists only in the disposable test home and
            # refers only to the tiny repository this script creates.
            (Path(env["CODEX_HOME"]) / "config.toml").write_text(
                f'[projects.{json.dumps(str(root))}]\ntrust_level = "trusted"\n'
            )
        if client == "gemini":
            config_dir = Path(env["HOME"]) / ".gemini"
            config_dir.mkdir()
            (config_dir / "trustedFolders.json").write_text(
                json.dumps({str(root): "TRUST_FOLDER"})
            )

        def run(*args, stdin=""):
            return command(args, root, env, stdin)

        def discover():
            if client == "codex":
                return any(
                    s["name"] == "firelens"
                    for s in json.loads(run(exe, "mcp", "list", "--json"))
                )
            if client == "claude":
                return "firelens:" in run(exe, "mcp", "list")
            if client == "cursor":
                return "firelens" in run(exe, "mcp", "list")
            if client == "gemini":
                output = command([exe, "mcp", "list"], root, env, combine=True)
                return any(
                    "firelens:" in line and "Connected" in line
                    for line in output.splitlines()
                )
            if client == "pi":
                output = run(
                    exe,
                    "--offline",
                    "--no-session",
                    "--no-extensions",
                    "--mode",
                    "rpc",
                    "--approve",
                    stdin='{"type":"get_commands"}\n',
                )
                replies = [json.loads(line) for line in output.splitlines()]
                response = next(
                    r
                    for r in replies
                    if r.get("command") == "get_commands" and r.get("success")
                )
                return any(
                    c["name"] == "skill:firelens" and c["source"] == "skill"
                    for c in response["data"]["commands"]
                )
            if client == "opencode":
                return any(
                    "firelens" in line
                    and "connected" in line
                    and "disconnected" not in line
                    for line in run(exe, "mcp", "list").splitlines()
                )
            raise ValueError(f"No discovery check for {client}")

        version = run(exe, "--version").strip().splitlines()[0]
        cli = str(bin_dir / "firelens")
        config = root / config_path(root, client, None)
        managed = {config}
        flags = []
        if auto:
            managed.add(root / HARNESSES[client].routing_file)
            flags = ["--mode", "auto"]
        # Start with a clean fixture. Some clients install dependencies on the
        # first discovery, so make that first inspection after registration.
        if any(p.exists() for p in managed):
            raise RuntimeError("Expected an empty project configuration")
        trial = run(
            cli,
            "context",
            "--symbol",
            "pricing.discount",
            "--task",
            "refactor",
            "--budget",
            "800",
        )
        if not all(
            x in trial
            for x in (
                "pricing.py:1-2",
                "checkout.py:4",
                "tests/test_checkout.py:4-5",
                "→",
            )
        ):
            raise RuntimeError("The installed CLI did not find the expected evidence")
        register = [cli, "client", "install", client, *flags]
        if "Preview only" not in run(*register) or any(p.exists() for p in managed):
            raise RuntimeError("Preview mutated the project")
        run(*register, "--apply")
        content = {p: p.read_bytes() for p in managed}
        if "unchanged" not in run(*register, "--apply") or any(
            p.read_bytes() != body for p, body in content.items()
        ):
            raise RuntimeError("Install was not idempotent")
        if not discover():
            raise RuntimeError(f"{client} did not discover the registration")

        status = "project CLI skill discovered via RPC"
        routing = verify_routing(client, root, env, cli) if auto else None
        if client in {"gemini", "opencode"}:
            status = "project stdio server connected"
        if client == "cursor":
            run(exe, "--trust", "mcp", "enable", "firelens")
            if "firelens_context" not in run(
                exe, "--trust", "mcp", "list-tools", "firelens"
            ):
                raise RuntimeError("Cursor did not discover the tool")
            status = "tool listed after approval inside fixture"
        if client == "codex":
            detail = json.loads(run(exe, "mcp", "get", "firelens", "--json"))
            transport = detail["transport"]
            if (
                not detail["enabled"]
                or transport["type"] != "stdio"
                or transport["env"]["FIRELENS_ALLOWED_ROOTS"] != str(root)
            ):
                raise RuntimeError("Incorrect Codex server transport")
            status = "enabled project stdio registration"
        if client == "claude":
            detail = run(exe, "mcp", "get", "firelens")
            if not all(
                item in detail
                for item in ("Pending approval", "stdio", str(root), "firelens-mcp")
            ):
                raise RuntimeError("Expected ordinary Claude Code project approval")
            status = "project stdio registration pending normal client approval"
        unregister = [cli, "client", "uninstall", client, *flags, "--apply"]
        run(*unregister)
        if (
            "unchanged" not in run(*unregister)
            or any(p.exists() for p in managed)
            or discover()
        ):
            raise RuntimeError("Client still sees an uninstalled integration")
        return dict(
            client=client,
            version=version,
            discovery=status,
            routing=routing,
            cli_trial=True,
            preview=True,
            idempotent=True,
            removed=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bin-dir",
        type=Path,
        required=True,
        help="Bin directory of an installed FireLens wheel",
    )
    parser.add_argument(
        "--clients",
        nargs="+",
        choices=CLIENTS,
        default=CLIENTS,
    )
    parser.add_argument("--auto", action="store_true", help="Check project routing too")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = []
    for client in args.clients:
        result = verify(client, args.bin_dir.resolve(), auto=args.auto)
        results.append(result)
        print(result, flush=True)
    args.output.write_text(
        json.dumps(
            {
                "platform": platform.platform(),
                "scope": "Temporary project registration and removal. No model requests or personal settings.",
                "results": results,
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
