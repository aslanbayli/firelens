import io
import json
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from app.core.config import Settings
from app.core.runtime import build_runtime
from app.interfaces.cli import run
from app.interfaces.client_config import CLIENTS, MCP_CONFIGS, SKILL, clean_json
from app.interfaces.client_setup import MAX_CONFIG_BYTES, plan


class ClientSetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / 'project "team" #é'
        self.root.mkdir()
        self.command = str(self.base / "tools with spaces/firelens-mcp")
        self.runtime = build_runtime(
            Settings(allowed_roots=[self.root], data_dir=self.base / "data")
        )

    def call(self, client, action="install", *args, code=0):
        with (
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            rc = run(
                [
                    "client",
                    action,
                    client,
                    "--repository",
                    str(self.root),
                    "--executable",
                    self.command,
                    *args,
                ],
                self.runtime,
            )
        self.assertEqual(rc, code, err.getvalue())
        return out.getvalue() + err.getvalue()

    def path(self, client, mode=None):
        return (
            self.root
            / plan(
                self.root, client, "install", mode=mode, executable=self.command
            ).relative
        )

    def test_explicit_project_file_only_and_idempotent_removal(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                file = self.path(client)
                preview = self.call(client)
                self.assertFalse(file.exists())
                self.assertIn("Preview only", preview)
                self.assertIn("firelens", preview)
                applied = self.call(client, "install", "--apply")
                self.assertTrue(
                    applied.startswith(preview.partition("Preview only")[0])
                )
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                first = file.stat()
                self.assertIn("unchanged", self.call(client, "install", "--apply"))
                self.assertEqual(first.st_ino, file.stat().st_ino)
                self.assertEqual(first.st_mtime_ns, file.stat().st_mtime_ns)
                if client == "pi":
                    self.assertEqual(file.read_text(), SKILL)
                else:
                    if client == "codex":
                        server = tomllib.loads(file.read_text())["mcp_servers"][
                            "firelens"
                        ]
                    elif client in {"claude", "cursor", "gemini"}:
                        server = json.loads(file.read_text())["mcpServers"]["firelens"]
                        self.assertEqual(server["args"], [])
                        if client == "gemini":
                            self.assertEqual(file, self.root / ".gemini/settings.json")
                            self.assertEqual(set(server), {"command", "args", "env"})
                        elif client == "cursor":
                            self.assertEqual(file, self.root / ".cursor/mcp.json")
                            self.assertEqual(set(server), {"command", "args", "env"})
                        else:
                            self.assertEqual(server["type"], "stdio")
                    else:
                        server = json.loads(file.read_text())["mcp"]["firelens"]
                    self.assertEqual(
                        server["command"],
                        [self.command] if client == "opencode" else self.command,
                    )
                    env = server.get("env", server.get("environment"))
                    self.assertEqual(
                        env,
                        {
                            "FIRELENS_ALLOWED_ROOTS": str(self.root),
                            "FIRELENS_RECIPIENT": f"project-{client}",
                        },
                    )
                self.assertIn("Preview only", self.call(client, "uninstall"))
                self.assertTrue(file.exists())
                self.call(client, "uninstall", "--apply")
                self.assertFalse(file.exists())
                self.assertIn("unchanged", self.call(client, "uninstall", "--apply"))
        self.assertFalse(self.runtime.settings.data_dir.exists())

    def test_optional_skill_for_each_client_and_unrelated_skill_protection(self):
        for client in CLIENTS:
            with self.subTest(client=client):
                path = self.path(client, mode="skill")
                if client == "cursor":
                    self.assertEqual(path, self.root / ".cursor/skills/firelens/SKILL.md")
                self.call(client, "install", "--mode", "skill", "--apply")
                self.assertIn("native search", path.read_text())
                self.assertIn("--query", path.read_text())
                path.write_text("custom")
                for action in ("install", "uninstall"):
                    self.call(client, action, "--mode", "skill", "--apply", code=2)
                self.assertEqual(path.read_text(), "custom")

    def test_pi_mcp_is_explicit_and_separate_from_the_legacy_skill(self):
        self.call("pi", "install", "--apply")
        path = self.root / ".pi/mcp.json"
        self.assertFalse(path.exists())
        self.call("pi", "install", "--mode", "mcp", "--apply")
        server = json.loads(path.read_text())["mcpServers"]["firelens"]
        self.assertEqual(server["command"], self.command)
        self.assertEqual(server["type"], "stdio")
        self.assertEqual(server["exposure"], "direct")
        self.call("pi", "uninstall", "--mode", "mcp", "--apply")
        self.assertFalse(path.exists())
        self.assertEqual(self.path("pi").read_text(), SKILL)

    def test_auto_mode_previews_both_parts_then_applies_each_once(self):
        args = ("--mode", "auto")
        for client in CLIENTS:
            with self.subTest(client=client):
                preview = self.call(client, "install", *args)
                self.assertIn("Preview only", preview)
                self.assertGreaterEqual(preview.count("@@"), 4)
                self.assertIn("Applied", self.call(client, "install", *args, "--apply"))
                self.assertIn(
                    "unchanged", self.call(client, "install", *args, "--apply")
                )
                self.assertIn(
                    "Applied", self.call(client, "uninstall", *args, "--apply")
                )
                self.assertFalse(any(p.is_file() for p in self.root.rglob("*")))

    def test_project_guidance_is_explicit_and_reversible(self):
        for client, file in (("codex", "AGENTS.md"), ("claude", "CLAUDE.md")):
            with self.subTest(client=client):
                args = ("--mode", "guidance")
                path = self.root / file
                self.assertIn(file, self.call(client, "install", *args))
                self.assertFalse(path.exists())
                self.call(client, "install", *args, "--apply")
                self.assertIn("firelens_context", path.read_text())
                self.assertIn("native tools", path.read_text())
                self.assertFalse((self.root / MCP_CONFIGS[client]).exists())
                self.call(client, "uninstall", *args, "--apply")
                self.assertFalse(path.exists())
                for original in (b"", b"private notes", b"private notes\r\n"):
                    path.write_bytes(original)
                    self.assertNotIn("private notes", self.call(client, "install", *args, "--apply"))
                    self.assertIn("unchanged", self.call(client, "install", *args, "--apply"))
                    self.call(client, "uninstall", *args, "--apply")
                    self.assertEqual(path.read_bytes(), original)
        self.assertIn("Claude Code and Codex", self.call("pi", "install", *args, code=2))

    def test_guidance_preserves_later_instructions_and_refuses_conflicts(self):
        path = self.root / "AGENTS.md"
        path.write_text("before")
        args = ("--mode", "guidance", "--apply")
        self.call("codex", "install", *args)
        block = path.read_text()
        path.write_text(block + "after")
        self.call("codex", "uninstall", *args)
        self.assertEqual(path.read_text(), "before\n\nafter")
        for edited in (block + block, block.replace("native tools", "other tools")):
            path.write_text(edited)
            for action in ("install", "uninstall"):
                self.call("codex", action, *args, code=2)
                self.assertEqual(path.read_text(), edited)

    def test_unrelated_bytes_comments_and_secrets_survive_without_diff_disclosure(self):
        for client, original in (
            (
                "codex",
                '# before\r\nmodel = "preserve-this"\r\n[mcp_servers.existing]\r\ncommand="other"',
            ),
            ("codex", ""),
            ("codex", "[mcp_servers]\n"),
            ("claude", '{"mcpServers":{"existing":{"command":"preserve-this"}}}\n'),
            (
                "claude",
                '{"settings":{"mcpServers":99},"mcpServers":{},"key":"preserve-this"}',
            ),
            ("claude", '{"keys":["preserve-this"]}'),
            ("claude", "{}"),
            ("cursor", '{"mcpServers":{"existing":{"url":"preserve-this"}}}\n'),
            ("opencode", '{"key":"preserve-this","mcp":{"other":{"command":["n"]}}}'),
            ("opencode", '{"mcp":{},"misc":123}'),
        ):
            with self.subTest(client=client, original=original):
                path = self.root / MCP_CONFIGS[client]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(original.encode())
                path.chmod(0o640)
                for action in ("install", "uninstall"):
                    preview = self.call(client, action, "--apply")
                    self.assertNotIn("preserve-this", preview)
                    self.assertIn("byte", preview)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                self.assertEqual(path.read_bytes(), original.encode())

    def test_existing_jsonc_keeps_comments_and_trailing_commas(self):
        path = self.root / "opencode.jsonc"
        original = '// team settings\n{\n "url":"https://x.example/a/*url*/",\n /* note */ "mcp": { "tool": {}, },\n}\n'
        path.write_text(original)
        self.call("opencode", "install", "--apply")
        self.assertIn("firelens", json.loads(clean_json(path.read_text(), True))["mcp"])
        self.assertFalse((self.root / "opencode.json").exists())
        self.call("opencode", "uninstall", "--apply")
        self.assertEqual(path.read_text(), original)
        (self.root / "opencode.json").write_text("{}")
        self.call("opencode", "install", "--apply", code=2)

    def test_uninstall_preserves_later_unrelated_json_edits(self):
        for client, outer in (
            ("claude", "mcpServers"),
            ("cursor", "mcpServers"),
            ("opencode", "mcp"),
        ):
            file = self.path(client)
            self.call(client, "install", "--apply")
            row = json.loads(file.read_text())
            row[outer]["other"] = {"command": "keep-private"}
            row["custom"] = {"enabled": True}
            file.write_text(json.dumps(row, separators=(",", ":")))
            preview = self.call(client, "uninstall", "--apply")
            self.assertNotIn("keep-private", preview)
            del row[outer]["firelens"]
            self.assertEqual(json.loads(file.read_text()), row)

    def test_conflicts_invalid_json_and_inline_toml_are_left_unchanged(self):
        for name, content in (
            ("codex", "[mcp_servers.firelens]\ncommand='private-existing'\n"),
            ("codex", "unknown = # private-existing"),
            ("claude", '{"mcpServers":{"firelens":{"cmd":"private-existing"}}}'),
            ("cursor", '{"mcpServers":{"firelens":{"command":"private-existing"}}}'),
            ("opencode", '{"mcp":{},"mcp":{"firelens":{}}}'),
            ("opencode", '{"mcp":[1]}'),
            ("claude", '{"mcpServers":'),
        ):
            path = self.root / MCP_CONFIGS[name]
            path.parent.mkdir(exist_ok=True)
            path.write_text(content)
            for action in ("install", "uninstall"):
                output = self.call(name, action, "--apply", code=2)
                self.assertNotIn("private-existing", output)
                self.assertEqual(path.read_text(), content)
        inline = self.root / MCP_CONFIGS["codex"]
        inline.write_text('mcp_servers={ other={ command="other" } }')
        self.call("codex", "install", "--apply", code=2)

    def test_linked_files_and_parents_are_refused(self):
        outside = self.base / "original"
        outside.write_text("{}")
        path = self.root / ".mcp.json"
        path.symlink_to(outside)
        self.call("claude", "install", "--apply", code=2)
        path.unlink()
        os.link(outside, path)
        self.call("claude", "install", "--apply", code=2)
        (self.root / ".codex").symlink_to(self.base, target_is_directory=True)
        self.call("codex", "install", "--apply", code=2)
        self.assertFalse((self.base / "config.toml").exists())
        self.assertEqual(outside.read_text(), "{}")

    def test_changed_underfoot_oversize_and_atomic_replace_failure(self):
        path = self.root / ".mcp.json"
        change = plan(self.root, "claude", "install")
        path.write_text("{}")
        with self.assertRaises(ValueError):
            change.apply()
        with patch(
            "app.interfaces.client_setup.os.replace", side_effect=OSError("disk full")
        ):
            self.call("claude", "install", "--apply", code=2)
        self.assertEqual(list(self.root.iterdir()), [path])
        self.assertEqual(path.read_text(), "{}")
        path.write_bytes(b" " * MAX_CONFIG_BYTES + b"{}")
        self.call("claude", "install", "--apply", code=2)

    def test_reject_unauthorized_roots_and_client_path_substitution(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(
                run(
                    [
                        "client",
                        "install",
                        "codex",
                        "--repository",
                        str(self.base),
                        "--apply",
                    ],
                    self.runtime,
                ),
                2,
            )
        with self.assertRaises(ValueError):
            plan(self.root, "claude", "install", executable="relative")
        with self.assertRaises(ValueError):
            plan(self.root, "opencode", "install", executable="/tmp/{file:somewhere}")
