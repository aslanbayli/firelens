"""Project extensions for clients with JavaScript hooks. Routing stays in FireLens."""

import json
from pathlib import Path

# Both clients load plain ECMAScript from a project-local .ts file. No package
# installation, filesystem access or shell interpolation is needed by the hook.
_ROUTE = r"""// Managed by firelens client
import { execFile } from "node:child_process";

async function route(prompt, cwd) {
  if (typeof prompt !== "string" || !prompt || prompt.length > 16384) return "";
  if (typeof cwd !== "string" || !cwd) return "";
  const options = { cwd, timeout: 1000, killSignal: "SIGKILL", maxBuffer: 2048 };
  try {
    return await new Promise((resolve) => {
      const child = execFile(EXECUTABLE, ["route", "--client", CLIENT], options,
        (error, stdout) => resolve(error ? "" : stdout.trim()));
      child.stdin.on("error", () => resolve(""));
      child.stdin.end(JSON.stringify({ prompt, cwd }));
    });
  } catch {
    return "";
  }
}
"""

_PI = r"""
export default function firelens(pi) {
  pi.on("before_agent_start", async (event, ctx) => {
    if (event?.messageType === "custom") return;
    const hint = await route(event?.prompt, ctx?.cwd);
    if (!hint) return;
    const sections = event.systemPromptOptions?.sections;
    if (sections) sections.firelens = hint;
    else if (typeof event.systemPrompt === "string") {
      return { systemPrompt: event.systemPrompt + "\n\n" + hint };
    }
  });
}
"""

_OPENCODE = r"""
function promptText(parts) {
  if (typeof parts === "string") return parts;
  if (!Array.isArray(parts)) return "";
  return parts.filter(p => p?.type === "text" && typeof p.text === "string" && !p.synthetic && !p.ignored)
    .map(p => p.text).join("\n");
}

export default {
  id: "firelens",
  // V1 separates outgoing messages from the system prompt. Keep only the
  // static hint between these hooks, never user input or conversation history.
  async server({ directory }) {
    const pending = new Map();
    return {
      "experimental.chat.messages.transform": async (_, { messages }) => {
        const last = messages?.at?.(-1);
        const sessionID = last?.info?.sessionID;
        if (!sessionID) return;
        pending.delete(sessionID);
        if (last.info.role !== "user") return;
        const hint = await route(promptText(last.parts), directory);
        if (!hint) return;
        if (pending.size >= 128) pending.delete(pending.keys().next().value);
        pending.set(sessionID, hint);
      },
      "experimental.chat.system.transform": async ({ sessionID }, { system }) => {
        const hint = pending.get(sessionID);
        pending.delete(sessionID);
        if (hint && Array.isArray(system)) system.push(hint);
      },
    };
  },
  // V2 offers a single hook for an outgoing agent request.
  async setup(ctx) {
    await ctx.session.hook("context", async ({ messages, system }) => {
      const last = messages?.at?.(-1);
      if (last?.role !== "user") return;
      const hint = await route(promptText(last.content), ctx.location?.directory);
      if (hint && Array.isArray(system)) system.push({ type: "text", text: hint });
    });
  },
};
"""


def extension(client: str, executable: str) -> str:
    if client not in {"pi", "opencode"}:
        raise ValueError("Expected Pi or OpenCode")
    if not Path(executable).is_absolute() or not executable.isprintable():
        raise ValueError("Use an absolute path to the FireLens CLI executable")
    helper = _ROUTE.replace("CLIENT", json.dumps(client)).replace(
        "EXECUTABLE", json.dumps(executable)
    )
    return helper + (_PI if client == "pi" else _OPENCODE)
