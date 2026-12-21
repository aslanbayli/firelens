import json
import os
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.interfaces.client_config import clean_json, command_hook, config_path
from app.interfaces.client_setup import plan
from app.interfaces.harnesses import HARNESSES


class AutoInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.bin = self.root / "tool's bin #1; whoami"
        self.mcp = str(self.bin / "firelens-mcp")

    def change(self, client, action="install", mode="auto"):
        return plan(self.root, client, action, mode=mode, executable=self.mcp)

    def test_preview_install_remove_and_repeat(self):
        for client, spec in HARNESSES.items():
            with self.subTest(client=client):
                registration = self.root / config_path(self.root, client, None)
                adapter = self.root / spec.routing_file
                install = self.change(client)
                self.assertTrue(install.changed)
                self.assertIn(spec.routing_file, install.preview())
                self.assertFalse(registration.exists())
                self.assertFalse(adapter.exists())
                install.apply()
                self.assertFalse(self.change(client).changed)
                self.assertTrue(registration.exists())
                self.assertEqual(adapter.stat().st_mode & 0o777, 0o600)
                body = adapter.read_text()
                if spec.routing == "hook":
                    hooks = json.loads(body)["hooks"]
                    command = hooks[spec.event][0]["hooks"][0]
                    self.assertEqual(
                        shlex.split(command["command"]),
                        [str(self.bin / "firelens"), "route", "--client", client],
                    )
                    self.assertEqual(
                        command["timeout"], 2000 if client == "gemini" else 2
                    )
                elif spec.routing == "extension":
                    self.assertIn('"route", "--client"', body)
                else:
                    self.assertIn("Static project rule", install.preview())
                    self.assertIn("alwaysApply: true", body)
                self.change(client, "uninstall").apply()
                self.assertFalse(registration.exists())
                self.assertFalse(adapter.exists())
                self.assertFalse(self.change(client, "uninstall").changed)

    def test_default_registrations_survive_auto_uninstall(self):
        for client in HARNESSES:
            with self.subTest(client=client):
                default = self.change(client, mode=None)
                default.apply()
                path = self.root / default.relative
                original = path.read_bytes()
                self.change(client).apply()
                self.change(client, "uninstall").apply()
                self.assertEqual(path.read_bytes(), original)
                self.assertFalse(self.change(client, mode=None).changed)

    def test_preserve_other_hooks_and_unrelated_config_bytes(self):
        group = {"hooks": [{"type": "command", "command": "private-command"}]}
        for client in ("claude", "codex", "gemini"):
            event = HARNESSES[client].event
            path = self.root / HARNESSES[client].routing_file
            path.parent.mkdir(exist_ok=True)
            for hooks in (
                None,
                {},
                {"SessionStart": [group]},
                {event: []},
                {event: [group]},
            ):
                with self.subTest(client=client, hooks=hooks):
                    doc = {"secret": "private-token", "nested": {"hooks": {}}}
                    if hooks is not None:
                        doc["hooks"] = hooks
                    original = json.dumps(doc, separators=(",", ":")) + "\r\n"
                    if client == "gemini":
                        original = "// Header\n" + original[:-3] + ",}\n"
                    path.write_bytes(original.encode())
                    path.chmod(0o640)
                    for action in ("install", "uninstall"):
                        change = self.change(client, action)
                        self.assertNotIn("private-token", change.preview())
                        self.assertNotIn("private-command", change.preview())
                        change.apply()
                        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                    self.assertEqual(path.read_bytes(), original.encode())

    def test_preserve_new_siblings_when_editor_reformats(self):
        self.change("claude").apply()
        path = self.root / ".claude/settings.json"
        doc = json.loads(path.read_text())
        sibling = {"hooks": [{"type": "command", "command": "private-command"}]}
        doc["hooks"]["UserPromptSubmit"].insert(0, sibling)
        doc["permissions"] = {"allow": []}
        path.write_text(json.dumps(doc, separators=(",", ":")))
        uninstall = self.change("claude", "uninstall")
        self.assertNotIn("private-command", uninstall.preview())
        uninstall.apply()
        doc["hooks"]["UserPromptSubmit"].pop()
        self.assertEqual(json.loads(path.read_text()), doc)

    def test_preserve_edited_duplicate_or_unsafe_files(self):
        for client in ("pi", "opencode", "cursor"):
            with self.subTest(client=client):
                path = self.root / HARNESSES[client].routing_file
                path.parent.mkdir(parents=True)
                path.write_text("private")
                with self.assertRaises(ValueError):
                    self.change(client)
                self.assertEqual(path.read_text(), "private")
                self.assertFalse(
                    (self.root / config_path(self.root, client, None)).exists()
                )
        path = self.root / ".claude/settings.json"
        path.parent.mkdir()
        handlers = command_hook("claude", str(self.bin / "firelens"))
        original = handlers["UserPromptSubmit"]
        for events in (None, [1], original * 2, [{**original[0], "matcher": "*"}]):
            path.write_text(json.dumps({"hooks": {"UserPromptSubmit": events}}))
            for action in ("install", "uninstall"):
                with self.assertRaises(ValueError):
                    self.change("claude", action)
        path.unlink()
        path.symlink_to(self.root / "missing")
        with self.assertRaises(ValueError):
            self.change("claude")

    def test_repair_missing_files_without_overwriting_another_registration(self):
        self.change("codex").apply()
        for name in (".codex/hooks.json", ".codex/config.toml"):
            path = self.root / name
            expected = path.read_bytes()
            path.unlink()
            self.change("codex").apply()
            self.assertEqual(path.read_bytes(), expected)
        self.assertFalse(self.change("codex").changed)

    def test_unsafe_paths_and_interpolation_are_rejected(self):
        for name in ("firelens", "/dir/\nfirelens", "/$HOME/firelens"):
            with self.assertRaises(ValueError):
                command_hook("gemini", name)
        with self.assertRaises(ValueError):
            plan(self.root, "gemini", "install", executable="/$HOME/firelens-mcp")

    def test_two_files_roll_back_if_second_changes_since_preview(self):
        first = self.root / ".mcp.json"
        second = self.root / ".claude/settings.json"
        first.write_bytes(b'{"unrelated": true}\r\n')
        first.chmod(0o640)
        scheduled = self.change("claude")
        second.parent.mkdir()
        second.write_text('{"private":1}')
        with self.assertRaises(ValueError):
            scheduled.apply()
        self.assertEqual(first.read_bytes(), b'{"unrelated": true}\r\n')
        self.assertEqual(first.stat().st_mode & 0o777, 0o640)
        self.assertEqual(second.read_text(), '{"private":1}')

    def test_uninstall_restores_deleted_hook_on_second_file_error(self):
        self.change("claude").apply()
        hook = self.root / ".claude/settings.json"
        hook.chmod(0o640)
        expected = hook.read_bytes()
        remove = self.change("claude", "uninstall")
        (self.root / ".mcp.json").write_text("{}")
        with self.assertRaises(ValueError):
            remove.apply()
        self.assertEqual(hook.read_bytes(), expected)
        self.assertEqual(hook.stat().st_mode & 0o777, 0o640)

    def test_gemini_applies_both_changes_atomically(self):
        path = self.root / ".gemini/settings.json"
        path.parent.mkdir()
        path.write_text("{}")
        with patch("app.interfaces.client_setup.os.replace", wraps=os.replace) as write:
            self.change("gemini").apply()
            write.assert_called_once()
        self.assertEqual(set(json.loads(path.read_text())), {"mcpServers", "hooks"})
        self.change("gemini", "uninstall").apply()
        self.assertEqual(path.read_text(), "{}")

    def test_opencode_v2_detects_nested_map_and_restores_jsonc(self):
        original = (
            '// existing server\n{"mcp": {"servers": {'
            '"other": {"type":"local", "command":["private-command"]},'
            '},}, "settings": {},}\n'
        )
        path = self.root / "opencode.jsonc"
        path.write_text(original)
        change = self.change("opencode")
        self.assertNotIn("private-command", change.preview())
        change.apply()
        mcp = json.loads(clean_json(path.read_text(), True))["mcp"]
        self.assertNotIn("firelens", mcp)
        self.assertEqual(mcp["servers"]["firelens"]["command"], [self.mcp])
        self.assertIs(mcp["servers"]["firelens"]["codemode"], False)
        self.assertFalse(self.change("opencode").changed)
        self.change("opencode", "uninstall").apply()
        self.assertEqual(path.read_text(), original)

    def test_opencode_v2_preserves_independent_code_mode_choice(self):
        path = self.root / "opencode.json"
        path.write_text('{"mcp":{"servers":{}}}')
        self.change("opencode", mode="mcp").apply()
        doc = json.loads(path.read_text())
        entry = doc["mcp"]["servers"]["firelens"]
        for preference in (True, False, None):
            if preference is None:
                del entry["codemode"]
            else:
                entry["codemode"] = preference
            original = json.dumps(doc)
            path.write_text(original)
            self.change("opencode").apply()
            self.change("opencode", "uninstall").apply()
            self.assertEqual(path.read_text(), original)

    def test_opencode_v1_server_named_servers_keeps_flat_layout(self):
        path = self.root / "opencode.json"
        original = '{"mcp":{"servers":{"type":"local","command":["example"]}}}'
        path.write_text(original)
        self.change("opencode").apply()
        mcp = json.loads(path.read_text())["mcp"]
        self.assertNotIn("codemode", mcp["firelens"])
        self.change("opencode", "uninstall").apply()
        self.assertEqual(path.read_text(), original)
