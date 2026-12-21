"""Project integrations and the routing mechanism each harness supports."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Harness:
    mcp_config: str
    skill_dir: str
    routing: Literal["hook", "extension", "rule"]
    routing_file: str
    event: str | None = None
    guidance_file: str | None = None
    default_mode: Literal["mcp", "skill"] = "mcp"


HARNESSES = {
    "codex": Harness(
        ".codex/config.toml",
        ".agents",
        "hook",
        ".codex/hooks.json",
        event="UserPromptSubmit",
        guidance_file="AGENTS.md",
    ),
    "claude": Harness(
        ".mcp.json",
        ".claude",
        "hook",
        ".claude/settings.json",
        event="UserPromptSubmit",
        guidance_file="CLAUDE.md",
    ),
    "cursor": Harness(
        ".cursor/mcp.json", ".cursor", "rule", ".cursor/rules/firelens.mdc"
    ),
    # Older Pi releases can use the CLI skill without native MCP support.
    "pi": Harness(
        ".pi/mcp.json",
        ".pi",
        "extension",
        ".pi/extensions/firelens.ts",
        default_mode="skill",
    ),
    "opencode": Harness(
        "opencode.json", ".opencode", "extension", ".opencode/plugins/firelens.ts"
    ),
    "gemini": Harness(
        ".gemini/settings.json",
        ".gemini",
        "hook",
        ".gemini/settings.json",
        event="BeforeAgent",
    ),
}
CLIENTS = tuple(HARNESSES)
