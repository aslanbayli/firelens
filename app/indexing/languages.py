"""Explicit source eligibility independent of any provider's recursive discovery."""

from pathlib import PurePosixPath

EXTENSIONS = {
    "python": ".py",
    "javascript": ".js .jsx .mjs .cjs",
    "typescript": ".ts .tsx .mts .cts",
    "go": ".go",
    "rust": ".rs",
    "java": ".java",
    "kotlin": ".kt .kts",
    "csharp": ".cs",
    "c": ".c .h",
    "cpp": ".cpp .hpp .cc .cxx .cu .cuh .metal",
    "objc": ".m .mm",
    "ruby": ".rb .rake",
    "php": ".php",
    "swift": ".swift",
    "scala": ".scala",
    "dart": ".dart",
    "bash": ".sh .bash",
    "powershell": ".ps1 .psm1 .psd1",
    "sql": ".sql",
    "r": ".r",
    "lua": ".lua .luau",
    "elixir": ".ex .exs",
    "julia": ".jl",
    "groovy": ".groovy .gradle",
    "zig": ".zig",
    "vue": ".vue",
    "svelte": ".svelte",
    "astro": ".astro",
    "html": ".htm .html",
    "css": ".css",
    "fortran": ".f .f90 .f95 .f03 .f08",
    "verilog": ".v .sv .svh .vh",
    "terraform": ".tf .tfvars .hcl",
    "erlang": ".erl .hrl .escript",
    "ocaml": ".ml .mli",
    "vbnet": ".vb",
    "solidity": ".sol",
    "pascal": ".pas .pp .dpr .dpk .lpr",
    "markdown": ".md .markdown .mdx",
    "restructuredtext": ".rst",
}
BY_SUFFIX = {ext: name for name, exts in EXTENSIONS.items() for ext in exts.split()}
CONFIGURATIONS = frozenset(
    {
        "package.json",
        "tsconfig.json",
        "jsconfig.json",
        "go.mod",
        "Cargo.toml",
        "pnpm-workspace.yaml",
        "pyproject.toml",
    }
)
TEXT_ONLY = frozenset({"configuration", "markdown", "restructuredtext", "html"})


def language_for(path: str) -> str | None:
    file = PurePosixPath(path)
    if file.name in CONFIGURATIONS:
        return "configuration"
    return BY_SUFFIX.get(file.suffix.casefold())
