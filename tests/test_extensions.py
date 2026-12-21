"""Exercise the generated modules with the same hooks the clients call."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.interfaces.extensions import extension

NODE = shutil.which("node")

# This executable accepts only the documented argv and stdin contract. Every
# prompt other than the test cases below returns an intentionally wrong hint.
ROUTER = r"""#!/usr/bin/env python3
import json, os, sys, time

assert sys.argv[1:] == ["route", "--client", os.environ["CLIENT"]]
payload = json.load(sys.stdin)
prompt = payload["prompt"]
assert payload == {"prompt": prompt, "cwd": os.getcwd()}
if prompt == "native":
    sys.exit(0)
if prompt == "failure":
    print("partial")
    sys.exit(1)
if prompt == "timeout":
    time.sleep(10)
if prompt == "overflow":
    print("x" * 4096)
elif prompt == "first\nsecond":
    print("guide")
else:
    print("unexpected")
"""


class ExtensionTests(unittest.TestCase):
    def test_reject_unrecognized_client_and_unsafe_executable(self):
        for client, path in (("other", "/bin/tool"), ("pi", "tool"), ("pi", "/a\nb")):
            with self.subTest(client=client), self.assertRaises(ValueError):
                extension(client, path)

    @unittest.skipUnless(NODE, "Node is needed to exercise JavaScript hooks")
    def check_hooks(self, client, script):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cli = root / """tool's "CLIENT"; $HOME"""
            cli.write_text(ROUTER)
            cli.chmod(0o700)
            (root / "adapter.mjs").write_text(extension(client, str(cli)))
            result = subprocess.run(
                [NODE, "--input-type=module", "-"],
                cwd=root,
                env={
                    "CLIENT": client,
                    "PATH": os.pathsep.join(
                        (str(Path(sys.executable).parent), os.defpath)
                    ),
                },
                input='import adapter from "./adapter.mjs";\n'
                'import assert from "node:assert/strict";\n' + script,
                text=True,
                capture_output=True,
                check=False,
                timeout=6,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout + result.stderr, "")

    def test_pi_system_section_legacy_fallback_and_silent_failures(self):
        self.check_hooks(
            "pi",
            r"""
let start;
adapter({on(event, handler) {
  assert.equal(event, "before_agent_start");
  start = handler;
}});
const ctx = {cwd: process.cwd()};
const prompt = "first\nsecond";
const sections = {existing: "unchanged"};
assert.equal(await start({prompt, systemPromptOptions: {sections}}, ctx), undefined);
assert.deepEqual(sections, {existing: "unchanged", firelens: "guide"});
assert.deepEqual(await start({prompt, systemPrompt: "base"}, ctx), {systemPrompt: "base\n\nguide"});
assert.equal(await start({prompt, messageType: "custom", systemPrompt: "base"}, ctx), undefined);
for (const text of ["native", "failure", "overflow", "timeout", "x".repeat(16385), null, {}]) {
  assert.equal(await start({prompt: text, systemPrompt: "base"}, ctx), undefined);
}
""",
        )

    def test_opencode_v1_matches_one_system_request_in_the_right_session(self):
        self.check_hooks(
            "opencode",
            r"""
const hooks = await adapter.server({directory: process.cwd()});
const messages = hooks["experimental.chat.messages.transform"];
async function system(sessionID) {
  const output = {system: ["base"]};
  await hooks["experimental.chat.system.transform"]({sessionID}, output);
  return output.system;
}
const user = {info: {role: "user", sessionID: "a"}, parts: [
  {type: "text", text: "first"}, {type: "text", synthetic: true, text: "hidden"},
  {type: "text", ignored: true, text: "omit"}, {type: "file", text: "file"},
  {type: "text", text: "second"}
]};
const original = JSON.stringify(user);
assert.deepEqual(await system("a"), ["base"]);
await messages({}, {messages: [user]});
assert.deepEqual(await system("b"), ["base"]);
assert.deepEqual(await system("a"), ["base", "guide"]);
assert.deepEqual(await system("a"), ["base"]);
assert.equal(JSON.stringify(user), original);
await messages({}, {messages: [user, {info: {role: "assistant", sessionID: "a"}, parts: user.parts}]});
await messages({}, {messages: [{}]});
assert.deepEqual(await system("a"), ["base"]);
""",
        )

    def test_opencode_v2_handles_strings_parts_and_incomplete_messages(self):
        self.check_hooks(
            "opencode",
            r"""
let context;
await adapter.setup({
  location: {directory: process.cwd()},
  session: {hook(name, handler) {
    assert.equal(name, "context");
    context = handler;
  }}
});
for (const content of ["first\nsecond", [{type: "text", text: "first\nsecond"}]]) {
  const messages = [{role: "user", content}];
  const original = JSON.stringify(messages);
  const system = [];
  await context({messages, system});
  assert.deepEqual(system, [{type: "text", text: "guide"}]);
  assert.equal(JSON.stringify(messages), original);
  await context({messages: [...messages, {role: "tool", content}], system});
  assert.equal(system.length, 1);
}
for (const content of ["native", [null], [42], {}, undefined]) {
  const system = [];
  await context({messages: [{role: "user", content}], system});
  assert.deepEqual(system, []);
}
""",
        )
