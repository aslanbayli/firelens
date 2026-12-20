"""Verify local project discovery in installed clients with disposable homes and no prompts."""

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from app.interfaces.client_config import CLIENTS, config_path
from benchmarks.fixtures.repository import create


def isolated_env(temp, bin_dir):
    home = temp / "home"
    for folder in (home / ".codex", temp / "tmp"):
        folder.mkdir(parents=True)
    path = [str(bin_dir)]
    if node := shutil.which("node"):
        path.append(str(Path(node).parent))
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
        "FIRELENS_DATA_DIR": str(temp / "data"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "CI": "1",
        "NO_COLOR": "1",
        "TERM": "dumb",
        "DO_NOT_TRACK": "1",
        "DISABLE_TELEMETRY": "1",
    }


def command(args, root, env, stdin=""):
    with subprocess.Popen(
        args,
        cwd=root,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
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


def verify(client, bin_dir):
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
            return "firelens" in json.loads(run(exe, "debug", "config")).get("mcp", {})

        version = run(exe, "--version").strip().splitlines()[0]
        cli = str(bin_dir / "firelens")
        config = root / config_path(root, client, None)
        if discover() or config.exists():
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
        register = [cli, "client", "install", client]
        if "Preview only" not in run(*register) or config.exists():
            raise RuntimeError("Preview mutated the project")
        run(*register, "--apply")
        content = config.read_bytes()
        if (
            "unchanged" not in run(*register, "--apply")
            or config.read_bytes() != content
        ):
            raise RuntimeError("Install was not idempotent")
        if not discover():
            raise RuntimeError(f"{client} did not discover the registration")

        status = "project CLI skill discovered via RPC"
        if client == "cursor":
            status = "project server listed by cursor-agent"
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
        if client == "opencode":
            detail = run(exe, "mcp", "list")
            if not any(
                "firelens" in line
                and "connected" in line
                and "disconnected" not in line
                for line in detail.splitlines()
            ):
                raise RuntimeError("OpenCode did not connect to the server")
            status = "project stdio server connected"
        unregister = [cli, "client", "uninstall", client, "--apply"]
        run(*unregister)
        if "unchanged" not in run(*unregister) or config.exists() or discover():
            raise RuntimeError("Client still sees an uninstalled integration")
        return dict(
            client=client,
            version=version,
            discovery=status,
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
        "--clients", nargs="+", choices=CLIENTS,
        default=["codex", "claude", "pi", "opencode"],
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    results = []
    for client in args.clients:
        result = verify(client, args.bin_dir.resolve())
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
