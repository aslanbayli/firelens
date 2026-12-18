"""Install a local wheel, sdist and source tree offline with uv or pip."""

import argparse
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

from benchmarks.fixtures.repository import CASES, SCENARIOS
from benchmarks.stdio import StdioClient, context_flags

ROOT = Path(__file__).resolve().parents[1]
LICENSES = [
    "LICENSE.md",
    "NOTICE",
    "THIRD_PARTY.md",
    "notices/FireLens-LICENSE-MIT",
    "notices/Graphify-LICENSE",
    "notices/Graphify-LICENSE-MIT",
    "notices/Graphify-NOTICE",
]
EXCLUDED = {
    ".git",
    ".env",
    ".env.local",
    ".venv",
    "docs",
    "FireLens-Blueprint",
    "__pycache__",
    "node_modules",
    "legacy",
    "acceleration",
    "mojo_engine",
}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def verify_archives(wheel, sdist, base):
    """Check the actual archives, including the complete reproducibility files."""
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        for name in names:
            check(not EXCLUDED.intersection(Path(name).parts), name)
            check(name.startswith("app/") or ".dist-info/" in name, name)
        for name in LICENSES:
            (entry,) = (p for p in names if p.endswith(".dist-info/licenses/" + name))
            check(archive.read(entry) == (ROOT / name).read_bytes(), entry)
        check("app/indexing/graphify_worker.py" in names, "Missing worker")
        check("app/indexing/graphify_cache.py" in names, "Missing AST cache adapter")
    with tarfile.open(sdist) as archive:
        for item in archive:
            check(not EXCLUDED.intersection(Path(item.name).parts), item.name)
            check(item.isdir() or item.isfile(), item.name)
        archive.extractall(base, filter="data")
    (source,) = base.iterdir()
    required = [
        *LICENSES,
        "uv.lock",
        "tests/test_context_protocols.py",
        "benchmarks/README.md",
        "benchmarks/stdio.py",
        "benchmarks/pilot_smoke.py",
        "benchmarks/fixtures/cases.json",
        "benchmarks/fixtures/pilot.json",
        "benchmarks/fixtures/twofer_test.go.txt",
        "benchmarks/trials/plan.py",
        "benchmarks/trials/surface.py",
        "benchmarks/trials/graph_control.py",
        "benchmarks/tokenizer/count.cjs",
        "benchmarks/tokenizer/package-lock.json",
        "benchmarks/results/arb.jsonl",
        "benchmarks/results/disjoint/arb.jsonl",
        "benchmarks/media/migration.cast",
        "benchmarks/media/migration.gif",
    ]
    for path in required:
        check((source / path).read_bytes() == (ROOT / path).read_bytes(), path)
    return source


def inventory(installation):
    (site,) = installation.glob("lib/python*/site-packages")
    packages = {}
    for dist in importlib.metadata.distributions(path=[str(site)]):
        metadata = dist.metadata
        name = metadata["Name"].lower().replace("_", "-")
        license_id = metadata.get("License-Expression") or metadata.get("License")
        if not license_id:
            license_id = next(
                (
                    c.rsplit(" :: ", 1)[-1]
                    for c in metadata.get_all("Classifier", [])
                    if c.startswith("License :: OSI Approved :: ")
                ),
                "unspecified",
            )
        packages[name] = {
            "version": dist.version,
            "license": license_id.strip().splitlines()[0][:120],
        }
        if name in ("firelens", "graphifyy"):
            for path in LICENSES:
                if name == "graphifyy" and not path.startswith("notices/Graphify-"):
                    continue
                file = (
                    path
                    if name == "firelens"
                    else path.removeprefix("notices/Graphify-")
                )
                check(
                    dist.read_text("licenses/" + file) == (ROOT / path).read_text(),
                    file,
                )
    check({"firelens", "graphifyy", "mcp"} <= packages.keys(), "Missing dependency")
    check(packages["firelens"]["license"] == "Apache-2.0", "Incorrect FireLens license")
    check(
        not {
            "torch",
            "sentence-transformers",
            "streamlit",
            "transformers",
            "mojo",
            "tree-sitter-pascal",
        }.intersection(packages),
        "Unexpected dependency",
    )
    return dict(sorted(packages.items()))


def elapsed(start):
    return round(1000 * (time.perf_counter() - start), 3)


def verify_install(package, wheelhouse, home, uv):
    home.mkdir()
    root = home / "project"
    root.mkdir()
    fixture = CASES["fixtures"]["python"]
    for path, text in fixture.items():
        target = root / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(text)
    tools = home / "tools"
    installation = tools / "firelens"
    commands = home / "bin" if uv else installation / "bin"
    env = {
        "HOME": str(home),
        "PATH": os.pathsep.join(
            [str(commands), str(Path(sys.executable).resolve().parent), os.defpath]
        ),
        "UV_CACHE_DIR": str(home / "uv-cache"),
        "UV_TOOL_DIR": str(tools),
        "UV_TOOL_BIN_DIR": str(commands),
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_NO_ENV_FILE": "1",
        "UV_OFFLINE": "1",
        "PIP_NO_INDEX": "1",
        "PIP_CONFIG_FILE": os.devnull,
        "PIP_NO_CACHE_DIR": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }

    def run(*args, cwd=root):
        result = subprocess.run(
            args, cwd=cwd, env=env, text=True, capture_output=True, timeout=360
        )
        if result.returncode:
            raise RuntimeError(
                f"{args[0]} exited {result.returncode}: {result.stderr[-1500:]}"
            )
        return result.stdout

    start = time.perf_counter()
    if uv:
        install_command = [uv, "tool", "install", "--python", "3.14"]
    else:
        run(sys.executable, "-m", "venv", "--without-pip", installation)
        pip = [sys.executable, "-m", "pip", "--python", commands / "python"]
        install_command = [*pip, "install", "--no-compile"]
    run(
        *install_command,
        "--no-index",
        "--find-links",
        wheelhouse,
        "." if package.is_dir() else package,
        cwd=package if package.is_dir() else root,
    )
    install = elapsed(start)
    packages = inventory(installation)
    installed_size = sum(
        path.stat().st_size
        for path in installation.rglob("*")
        if path.is_file() and not path.is_symlink()
    )
    cli = commands / "firelens"
    server = commands / "firelens-mcp"
    check("context" in run(cli, "--help"), "No context command")
    check(
        json.loads(run(cli, "status"))["status"] == "missing", "Expected an empty cache"
    )
    request = SCENARIOS["indirect-test"]["steps"][0]["request"]
    args = ["context", *context_flags(request)]
    start = time.perf_counter()
    answer = run(cli, *args)
    first = elapsed(start)
    for phrase in (
        "def discount(total):",
        "caller checkout.py:4",
        "test tests/test_checkout.py:4-5",
        "test_total → checkout.checkout → pricing.discount",
    ):
        check(phrase in answer, f"Missing {phrase}")
    check("display.discount" not in answer, "Unrelated caller")
    start = time.perf_counter()
    result = json.loads(run(cli, *args, "--json"))
    warm = elapsed(start)
    check(result["estimated_tokens"] <= request["budget"], "Overflow")
    test = next(i for i in result["items"] if i["group"] == "test")
    body = run(cli, "context", "--ref", test["ref"], "--detail", "implementation")
    check("assert checkout(20)" in body, "Cannot reopen the test")
    status = json.loads(run(cli, "index", "."))
    check(
        not status["refreshed"] and status["index_format_version"] == "5",
        "Unexpected rebuild",
    )
    check(status["provider"] == "graphifyy@0.9.130", "Wrong provider")
    search = json.loads(run(cli, "search", ".", "pricing.discount", "--mode", "exact"))
    check(
        search["ranked_results"][0]["file_path"] == "pricing.py", "Missing exact result"
    )
    with closing(StdioClient([server], env, cwd=root)) as client:
        (tool,) = client.rpc("tools/list", {})["tools"]
        check(tool["name"] == "firelens_context", "Unexpected default tools")
        reply = client.mcp(root, request)
        check(
            not reply["isError"] and "structuredContent" not in reply,
            "Invalid MCP output",
        )
        (content,) = reply["content"]
        check(content["text"] + "\n" == answer, "CLI and MCP differ")
    actual = {
        p.relative_to(root).as_posix(): p.read_text()
        for p in root.rglob("*")
        if p.is_file()
    }
    check(actual == fixture, "Unexpected project edits")
    if uv:
        run(uv, "tool", "uninstall", "firelens")
        check(not installation.exists(), "Tool environment was left behind")
    else:
        run(*pip, "uninstall", "-y", "firelens")
        (site,) = installation.glob("lib/python*/site-packages")
        check(
            not (site / "app" / "__init__.py").exists()
            and not list(site.glob("firelens-*.dist-info")),
            "Package was left behind",
        )
    check(
        not any(os.path.lexists(path) for path in (cli, server)),
        "Incomplete removal",
    )
    return {
        "install_ms": install,
        "installed_file_bytes": installed_size,
        "first_context_ms": first,
        "warm_cli_json_ms": warm,
        "cli_mcp_equal": True,
        "uninstalled": True,
        "provider": status["provider"],
        "package_count": len(packages),
    }, packages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--installer", choices=["uv", "pip"], default="uv")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    uv = None
    if args.installer == "uv":
        uv = shutil.which("uv")
        check(uv, "uv is required")
        version = subprocess.check_output([uv, "--version"], text=True).strip()
    else:
        version = importlib.metadata.version("pip")
    (wheel,) = args.dist.resolve().glob("firelens-*.whl")
    (sdist,) = args.dist.resolve().glob("firelens-*.tar.gz")
    report = {
        "platform": platform.platform(),
        "python": platform.python_version(),
        args.installer: version,
        "scope": "Empty installer caches and disposable homes. Local wheels only. Four-file fixture. No model requests.",
        "artifacts": {
            path.name: {
                "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
            for path in (wheel, sdist)
        },
    }
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        source = verify_archives(wheel, sdist, base / "extracted")
        for name, path in (("wheel", wheel), ("sdist", sdist), ("source", source)):
            metrics, packages = verify_install(
                path, args.wheelhouse.resolve(), base / name, uv
            )
            report[name] = metrics
            check(
                packages == report.setdefault("installed", packages),
                "Inconsistent installs",
            )
            print(name, metrics, flush=True)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
