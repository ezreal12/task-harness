"""task-harness self-tests for the opencode adapter.

Payloads have the shape omO 5.1.10 sends (hook_source "opencode-plugin", PascalCase tool names, snake_case input keys);
the shapes were recorded from a real opencode 1.19.3 + omO run. Hooks run as real processes.

  python -m unittest discover -s tests -v      (from the task-harness folder)
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPTS = REPO / "core" / "scripts"
HOOKS = REPO / "opencode" / "scripts" / "hooks.py"
CLAUDE_HOOKS = REPO / "claude-code" / "scripts" / "hooks.py"
sys.path.insert(0, str(SCRIPTS))
import harness_core as core  # noqa: E402
import mcp_server  # noqa: E402

class OpencodeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.keys = Path(self.tmp.name) / "keys"
        os.environ["TASK_HARNESS_KEY_DIR"] = str(self.keys)
        core.init_harness(self.root, "medium", core.OPENCODE)
        self.d = core.hdir(self.root)

    def tearDown(self):
        os.environ.pop("TASK_HARNESS_KEY_DIR", None)
        self.tmp.cleanup()

    def hook(self, mode, payload, args=(), extra_env=None, script=HOOKS, bridge=True):
        env = {k: v for k, v in os.environ.items() if k != "TASK_HARNESS_STOP_VIA"}
        env.update({"CLAUDE_PROJECT_DIR": str(self.root), "TASK_HARNESS_KEY_DIR": str(self.keys), **(extra_env or {})})
        base ={"session_id": "ses_1", "cwd": str(self.root), "permission_mode": "bypassPermissions"}
        if bridge:
            base["hook_source"] = "opencode-plugin"
        p = subprocess.run([sys.executable, str(script), mode, *args], input=json.dumps({**base, **payload}).encode("utf-8"),
                           capture_output=True, env=env)
        out = p.stdout.decode("utf-8").strip()
        return p.returncode, (json.loads(out) if out else None), p.stderr.decode("utf-8")

    def pre(self, tool, inp, call_id="call_1", **kw):
        return self.hook("pre", {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp, "tool_use_id": call_id}, **kw)

    def post(self, tool, inp, response, call_id="call_1"):
        return self.hook("post", {"hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": inp,
                                  "tool_response": response, "tool_use_id": call_id, "transcript_path": "x.jsonl"})


class BridgeTests(OpencodeCase):
    def test_calls_without_the_omo_marker_are_ignored(self):
        code, out, _ = self.pre("Bash", {"command": "echo x >> .harness/evidence.jsonl"}, bridge=False)
        self.assertEqual((code, out), (0, None))
        self.assertEqual(core.read_jsonl(self.d / "calls.jsonl"), [])

    def test_claude_adapter_ignores_omo_calls(self):
        code, out, _ = self.pre("Read", {"file_path": "src/calc.py"}, script=CLAUDE_HOOKS)
        self.assertEqual((code, out), (0, None))
        self.assertEqual(core.read_jsonl(self.d / "calls.jsonl"), [])

    def test_unreadable_input_blocks_with_exit_code_2(self):
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root)}
        p = subprocess.run([sys.executable, str(HOOKS), "pre"], input=b"{not json", capture_output=True, env=env)
        self.assertEqual(p.returncode, 2)


class PreToolUseTests(OpencodeCase):
    def test_tools_pass_without_registration_or_approval(self):
        for tool, inp in (("Glob", {"pattern": "*.py"}), ("Read", {"file_path": "src/calc.py"}),
                          ("Bash", {"command": "python -V"}), ("Write", {"file_path": "src/new.py", "content": "x"}),
                          ("TaskHarnessHarnessStatus", {}), ("PlaywrightBrowserSnapshot", {})):
            code, out, err = self.pre(tool, inp)
            self.assertEqual((code, out), (0, None), f"{tool}: {err}")

    def test_hook_commands_from_earlier_installs_still_run(self):
        code, _, _ = self.pre("Bash", {"command": "python -V"}, args=("--destructive", "allow"))
        self.assertEqual(code, 0)

    def test_direct_edits_of_harness_records_are_denied(self):
        for tool in ("Edit", "Write"):
            code, _, err = self.pre(tool, {"file_path": str(self.d / "evidence.jsonl")})
            self.assertEqual(code, 2, tool)
        code, _, _ = self.pre("Bash", {"command": "echo x >> .harness\\calls.jsonl"})
        self.assertEqual(code, 2)

    def test_patch_naming_a_harness_record_is_denied(self):
        patch = "*** Begin Patch\n*** Update File: .harness/state.json\n@@\n-a\n+b\n*** End Patch"
        code, _, err = self.pre("ApplyPatch", {"patch_text": patch})
        self.assertEqual(code, 2)
        self.assertIn(".harness/state.json", err)

    def test_unknown_tool_whose_arguments_name_a_record_is_denied(self):
        code, _, _ = self.pre("FsWriteFile", {"path": str(self.d / "unknowns.jsonl"), "content": "{}"})
        self.assertEqual(code, 2)
        code, _, _ = self.pre("FsWriteFile", {"path": "notes.txt", "content": "{}"})
        self.assertEqual(code, 0)

    def test_skill_documents_and_templates_pass(self):
        code, _, _ = self.pre("Read", {"file_path": str(core.GUIDES / "evidence.md")})
        self.assertEqual(code, 0)
        code, _, _ = self.pre("Edit", {"file_path": str(self.d / "charter.md")})
        self.assertEqual(code, 0)

    def test_bash_in_a_non_git_project_uses_the_installed_root(self):
        """opencode 1.19.3 + omO 5.1.10 give the bash PreToolUse hook "/" as cwd and CLAUDE_PROJECT_DIR in a project
        that is not a git repository (checked with a probe hook)."""
        slash = {"cwd": "/"}
        env = {"CLAUDE_PROJECT_DIR": "/"}
        cmd = {"command": "echo x >> .harness/evidence.jsonl"}
        code, _, _ = self.hook("pre", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": cmd,
                                       "tool_use_id": "b0", **slash}, extra_env=env)
        self.assertEqual(code, 0, "without --root the hook cannot find the project")
        code, _, _ = self.hook("pre", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": cmd,
                                       "tool_use_id": "b1", **slash}, args=("--root", str(self.root)), extra_env=env)
        self.assertEqual(code, 2)
        self.assertEqual([c["tool_use_id"] for c in core.read_jsonl(self.d / "calls.jsonl")], ["b1"])


class EvidenceTests(OpencodeCase):
    def test_post_records_signed_evidence_with_the_file_subject(self):
        self.pre("Read", {"file_path": "src/calc.py"})
        _, out, _ = self.post("Read", {"file_path": "src/calc.py"},
                              {"title": "read", "output": "<content>def add</content>", "metadata": {"truncated": False}})
        note = out["hookSpecificOutput"]["additionalContext"]
        eid = core.EV_RE.search(note).group(0)
        rec = core.read_jsonl(self.d / "evidence.jsonl")[0]
        self.assertEqual(rec["evidence_id"], eid)
        self.assertEqual(rec["provenance"]["platform"], "opencode")
        self.assertEqual(rec["subject"]["digest"], core.sha256_file(self.root / "src" / "calc.py"))
        self.assertEqual(core.run_check(self.root)["errors"], 0)

    def test_mcp_result_without_output_is_marked(self):
        self.post("Context7QueryDocs", {"library_id": "x"}, {"title": "context7_query_docs"})
        rec = core.read_jsonl(self.d / "evidence.jsonl")[0]
        self.assertTrue(any("no output" in x for x in rec["limitations"]))

    def test_failed_calls_show_up_as_calls_without_result(self):
        self.pre("Read", {"file_path": "missing.txt"}, call_id="call_a")
        self.pre("Read", {"file_path": "src/calc.py"}, call_id="call_b")
        self.post("Read", {"file_path": "src/calc.py"}, {"title": "read", "output": "x"}, call_id="call_b")
        gate = core.hook_gate(self.root, None, core.OPENCODE)
        self.assertEqual(gate["calls_without_result"], ["Read"])
        self.assertTrue(any("omO bridge runs no hook when a tool fails" in x for x in gate["limitations"]))
        self.assertEqual(gate["input_validation_failure_count"], 0)

    def test_invalid_calls_pass_through_and_count_as_input_validation_failures(self):
        """E2E: opencode routed a call to the unknown tool 'list' to its 'invalid' tool; the hook used to replace
        opencode's own error (which lists the available tools) with 'not registered'."""
        code, _, _ = self.pre("Invalid", {"tool": "list", "error": "Model tried to call unavailable tool 'list'."}, call_id="call_x")
        self.assertEqual(code, 0)
        gate = core.hook_gate(self.root, None, core.OPENCODE)
        self.assertEqual((gate["input_validation_failure_count"], gate["denied_calls"], gate["action_sequence"]), (1, [], []))


class StopTests(OpencodeCase):
    def test_stop_blocks_and_names_the_opencode_tool(self):
        _, out, _ = self.hook("stop", {"hook_event_name": "Stop", "stop_hook_active": False})
        self.assertEqual(out["decision"], "block")
        self.assertIn("task-harness_declare_incomplete", out["reason"])

    def test_driver_mode_leaves_the_decision_to_run_py(self):
        code, out, _ = self.hook("stop", {"hook_event_name": "Stop"}, extra_env={"TASK_HARNESS_STOP_VIA": "driver"})
        self.assertEqual((code, out), (0, None))
        self.assertEqual(core.load_state(self.root)["stop_blocks"], 0)
        log = [json.loads(x) for x in (self.d / "hook.log").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(log[-1]["decision"], "deferred")

    def test_driver_continues_the_session_until_stopping_is_allowed(self):
        fake = Path(self.tmp.name) / "fake_opencode.py"
        calls = Path(self.tmp.name) / "calls.txt"
        fake.write_text(textwrap.dedent(f"""
            import json, sys
            sys.path.insert(0, {str(SCRIPTS)!r})
            import harness_core as core
            argv = sys.argv[1:]
            with open({str(calls)!r}, "a", encoding="utf-8") as f:
                f.write(json.dumps(argv) + "\\n")
            if "--session" in argv:
                core.declare_incomplete({str(self.root)!r}, "fake agent gives up")
            print(json.dumps({{"type": "text", "sessionID": "ses_fake", "part": {{"text": "ok"}}}}))
        """), encoding="utf-8")
        env = {**os.environ, "TASK_HARNESS_KEY_DIR": str(self.keys)}
        p = subprocess.run([sys.executable, str(REPO / "opencode" / "scripts" / "run.py"), "--project", str(self.root),
                            "--opencode", str(fake), "--log", str(Path(self.tmp.name) / "run.jsonl"), "do the task"],
                           capture_output=True, env=env)
        summary = json.loads(p.stdout.decode("utf-8").strip().splitlines()[-1])
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8"))
        self.assertEqual(summary["outcome"], "declared-incomplete")
        argv = [json.loads(x) for x in calls.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(argv), 2)
        self.assertIn("ses_fake", argv[1])
        self.assertIn("task-harness_declare_incomplete", argv[1][-1], "the block reason is the next message")


class SetupTests(unittest.TestCase):
    def test_init_records_the_platform_and_copies_no_tool_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["TASK_HARNESS_KEY_DIR"] = str(Path(tmp) / "keys")
            try:
                core.init_harness(Path(tmp), "small", core.OPENCODE)
                d = core.hdir(Path(tmp))
                self.assertFalse((d / "tools.json").exists() or (d / "tool-presets.json").exists())
                self.assertEqual(core.load_state(Path(tmp))["platform"], "opencode")
            finally:
                os.environ.pop("TASK_HARNESS_KEY_DIR", None)

    def test_mcp_server_detects_the_opencode_client(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "TASK_HARNESS_KEY_DIR": str(Path(tmp) / "keys")}
            msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "opencode", "version": "1.19.3"}}},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "harness_init", "arguments": {"size": "small"}}}]
            p = subprocess.run([sys.executable, str(SCRIPTS / "mcp_server.py"), "--root", tmp],
                               input="\n".join(json.dumps(m) for m in msgs).encode("utf-8"), capture_output=True, env=env)
            replies = {r["id"]: r for r in map(json.loads, p.stdout.decode("utf-8").splitlines())}
            self.assertEqual(replies[2]["result"]["structuredContent"]["platform"], "opencode")

    def test_mcp_tool_list_matches_the_core_name_list(self):
        self.assertEqual([t["name"] for t in mcp_server.TOOLS], core.HARNESS_TOOL_NAMES)

    def test_both_installers_share_one_settings_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for platform in ("claude-code", "opencode", "claude-code"):
                subprocess.run([sys.executable, str(REPO / platform / "scripts" / "install.py"), "--project", tmp],
                               check=True, capture_output=True)
            settings = json.loads((Path(tmp) / ".claude" / "settings.json").read_text(encoding="utf-8"))
            commands = [h["command"] for g in settings["hooks"]["PreToolUse"] for h in g["hooks"]]
            self.assertEqual(len(commands), 2)
            self.assertTrue(any("/claude-code/scripts/hooks.py" in c for c in commands))
            self.assertTrue(any("/opencode/scripts/hooks.py" in c for c in commands))
            root = Path(tmp).resolve().as_posix()
            self.assertTrue(all(f'--root "{root}"' in h["command"] for e in ("PreToolUse", "PostToolUse", "Stop")
                                for g in settings["hooks"][e] for h in g["hooks"] if "/opencode/" in h["command"]))
            self.assertNotIn("env", settings, "no operator approval setting is written")
            config = json.loads((Path(tmp) / "opencode.json").read_text(encoding="utf-8"))
            self.assertIn("--platform", config["mcp"]["task-harness"]["command"])
            self.assertEqual(config["mcp"]["task-harness"]["command"][-1], "opencode")


if __name__ == "__main__":
    unittest.main()
