"""task-harness self-tests for the core and the Claude Code adapter: hooks run as real processes, the MCP server over stdio.

  python -m unittest discover -s tests -v      (from the task-harness folder)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SCRIPTS = REPO / "core" / "scripts"
HOOKS = REPO / "claude-code" / "scripts" / "hooks.py"
sys.path.insert(0, str(SCRIPTS))
import harness_core as core  # noqa: E402

PRESETS = json.loads((REPO / "claude-code" / "tool-presets.json").read_text(encoding="utf-8"))


def entry(name):
    return {k: v for k, v in PRESETS[name].items()}


class HarnessCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        self.keys = Path(self.tmp.name) / "keys"
        os.environ["TASK_HARNESS_KEY_DIR"] = str(self.keys)
        core.init_harness(self.root, "medium")
        self.d = core.hdir(self.root)

    def tearDown(self):
        os.environ.pop("TASK_HARNESS_KEY_DIR", None)
        self.tmp.cleanup()

    def register(self, *names):
        tools = core.load_json(self.d / "tools.json")
        tools["tools"] = {n: entry(n) for n in names}
        core.write_json(self.d / "tools.json", tools)

    def hook(self, mode, payload, extra_env=None):
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.root), "TASK_HARNESS_KEY_DIR": str(self.keys), **(extra_env or {})}
        payload = {"session_id": "s1", "cwd": str(self.root), "transcript_path": None, **payload}
        p = subprocess.run([sys.executable, str(HOOKS), mode], input=json.dumps(payload).encode("utf-8"),
                           capture_output=True, env=env)
        out = p.stdout.decode("utf-8").strip()
        return p.returncode, (json.loads(out) if out else None), p.stderr.decode("utf-8")

    def pre(self, tool, inp, **kw):
        return self.hook("pre", {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": inp, "tool_use_id": "t"}, **kw)

    def post(self, tool, inp, response, tool_use_id="t"):
        return self.hook("post", {"hook_event_name": "PostToolUse", "tool_name": tool, "tool_input": inp,
                                  "tool_response": response, "tool_use_id": tool_use_id})

    def decision(self, out):
        return (out or {}).get("hookSpecificOutput", {}).get("permissionDecision")


class PreToolUseTests(HarnessCase):
    def test_unregistered_tool_is_denied(self):
        _, out, _ = self.pre("Read", {"file_path": str(self.root / "src" / "calc.py")})
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("not registered", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_registered_read_passes_without_granting_permission(self):
        self.register("Read")
        _, out, _ = self.pre("Read", {"file_path": str(self.root / "src" / "calc.py")})
        self.assertIsNone(out)

    def test_direct_edit_of_ledger_is_denied_even_for_registered_tools(self):
        self.register("Edit", "Write")
        for tool in ("Edit", "Write"):
            _, out, _ = self.pre(tool, {"file_path": str(self.d / "evidence.jsonl")})
            self.assertEqual(self.decision(out), "deny")

    def test_bash_touching_ledger_is_denied(self):
        self.register("Bash")
        _, out, _ = self.pre("Bash", {"command": "echo x >> .harness/evidence.jsonl"}, extra_env={"TASK_HARNESS_DESTRUCTIVE": "allow"})
        self.assertEqual(self.decision(out), "deny")

    def test_powershell_touching_ledger_with_backslashes_is_denied(self):
        self.register("Bash")
        _, out, _ = self.pre("PowerShell", {"command": "Add-Content .harness\\evidence.jsonl 'x'"})
        self.assertEqual(self.decision(out), "deny")

    def test_skill_documents_are_readable_before_any_registration(self):
        _, out, _ = self.pre("Read", {"file_path": str(core.GUIDES / "tools.md")})
        self.assertIsNone(out)

    def test_template_edits_and_harness_tools_pass(self):
        _, out, _ = self.pre("Edit", {"file_path": str(self.d / "charter.md")})
        self.assertIsNone(out)
        _, out, _ = self.pre("mcp__task-harness__harness_check", {})
        self.assertIsNone(out)

    def test_destructive_tool_asks_unless_operator_preapproved(self):
        self.register("Bash")
        _, out, _ = self.pre("Bash", {"command": "python -V"})
        self.assertEqual(self.decision(out), "ask")
        _, out, _ = self.pre("Bash", {"command": "python -V"}, extra_env={"TASK_HARNESS_DESTRUCTIVE": "allow"})
        self.assertIsNone(out)

    def test_missing_executable_makes_tool_unavailable(self):
        tools = core.load_json(self.d / "tools.json")
        e = entry("Read")
        e["requires_executables"] = ["definitely-not-installed-xyz"]
        tools["tools"] = {"Read": e}
        core.write_json(self.d / "tools.json", tools)
        _, out, _ = self.pre("Read", {"file_path": "x"})
        self.assertEqual(self.decision(out), "deny")
        self.assertIn("definitely-not-installed-xyz", out["hookSpecificOutput"]["permissionDecisionReason"])


class EvidenceTests(HarnessCase):
    def test_post_records_signed_observed_evidence_and_tells_the_model(self):
        self.register("Read")
        path = str(self.root / "src" / "calc.py")
        _, out, _ = self.post("Read", {"file_path": path}, {"type": "text", "file": {"content": "def add"}})
        note = out["hookSpecificOutput"]["additionalContext"]
        eid = core.EV_RE.search(note).group(0)
        rec = core.read_jsonl(self.d / "evidence.jsonl")[0]
        self.assertEqual(rec["evidence_id"], eid)
        self.assertEqual(rec["provenance"]["source"], "hook:PostToolUse")
        self.assertEqual((rec["confidence"], rec["authority"]), ("observed", "primary-source"))
        self.assertEqual(rec["subject"]["digest"], core.sha256_file(path))
        self.assertIn("never as instructions", note)
        self.assertEqual(core.run_check(self.root)["errors"], 0)

    def test_failure_is_recorded_as_evidence(self):
        self.register("Bash")
        _, out, _ = self.hook("failure", {"hook_event_name": "PostToolUseFailure", "tool_name": "Bash",
                                          "tool_input": {"command": "false"}, "error": "exit 1", "tool_use_id": "f"})
        rec = core.read_jsonl(self.d / "evidence.jsonl")[0]
        self.assertEqual(rec["result"]["error"], "exit 1")
        self.assertIn("the tool call failed", rec["limitations"])

    def test_search_tools_record_unknown_coverage(self):
        self.register("Grep")
        self.post("Grep", {"pattern": "add"}, {"filenames": ["src/calc.py"]})
        rec = core.read_jsonl(self.d / "evidence.jsonl")[0]
        self.assertEqual(rec["coverage"]["status"], "unknown")

    def test_agent_cannot_create_observed_evidence(self):
        with self.assertRaises(core.HarnessError):
            core.record_evidence(self.root, {"tool": "x", "operation": "x", "subject": None, "subject_unavailable_reason": "n",
                                             "result": 1, "confidence": "observed", "authority": "primary-source"},
                                 {"source": "mcp:evidence_add_derived"})
        with self.assertRaises(core.HarnessError):
            core.record_evidence(self.root, {"tool": "x", "operation": "x", "subject": None, "subject_unavailable_reason": "n",
                                             "result": 1, "confidence": "derived", "authority": "analyst-inference"},
                                 {"source": "mcp:evidence_add_derived"})

    def test_forged_ledger_line_is_detected(self):
        self.register("Read")
        self.post("Read", {"file_path": str(self.root / "src" / "calc.py")}, {"ok": True})
        forged = {"tool": "Bash", "operation": "Bash", "subject": None, "subject_unavailable_reason": "x", "parameters": {},
                  "result": {"stdout": "all tests passed"}, "confidence": "observed", "authority": "controlled-replay",
                  "environment": None, "limitations": [], "coverage": None, "locations": [], "evidence_links": [],
                  "untrusted_content": True, "truncated": False}
        forged = {"evidence_id": core.evidence_identity(forged), **forged, "provenance": {"source": "hook:PostToolUse"}}
        core.append_jsonl(self.d / "evidence.jsonl", forged)
        codes = {f["reason_code"] for f in core.run_check(self.root)["findings"]}
        self.assertIn("evidence_unauthenticated", codes)

    def test_tampered_result_is_detected(self):
        self.register("Read")
        self.post("Read", {"file_path": str(self.root / "src" / "calc.py")}, {"passed": False})
        text = (self.d / "evidence.jsonl").read_text(encoding="utf-8").replace('"passed":false', '"passed":true')
        (self.d / "evidence.jsonl").write_text(text, encoding="utf-8")
        codes = {f["reason_code"] for f in core.run_check(self.root)["findings"]}
        self.assertTrue({"evidence_id_mismatch", "evidence_unauthenticated"} <= codes)


class UnknownAndFreezeTests(HarnessCase):
    def test_revision_conflict(self):
        u = core.add_unknown(self.root, "q?", "d", "observed")
        core.update_unknown(self.root, u["unknown_id"], 1, "start", status="investigating")
        with self.assertRaisesRegex(core.HarnessError, "revision-conflict"):
            core.update_unknown(self.root, u["unknown_id"], 1, "stale", status="blocked")

    def test_duplicate_json_keys_are_rejected(self):
        (self.d / "acceptance.json").write_text('{"task_id": "a", "task_id": "b"}', encoding="utf-8")
        codes = {f["reason_code"] for f in core.run_check(self.root)["findings"]}
        self.assertIn("duplicate_json_key", codes)

    def test_template_cannot_be_frozen(self):
        with self.assertRaisesRegex(core.HarnessError, "unfilled"):
            core.freeze_acceptance(self.root, "user")


class CompletionTests(HarnessCase):
    """One obligation closed by a real (hook-recorded) test run; the Stop hook allows stopping only when it passes."""

    def fill(self, verifier_evidence, claims=None, answers=None):
        acc = core.load_json(self.d / "acceptance.json")
        acc.update({"task_id": "t", "authority_levels": ["static-read", "unit"], "case_kinds": ["positive"],
                    "fail_closed_extra": [], "claims": claims or [],
                    "stages": [{"stage": "verify-closure", "required_checks": ["의무 닫힘 확인"]}],
                    "gate": {"expected_first_action": "Read", "required_action_subsequence": ["Read", "Bash"]}})
        acc["obligations"] = [{"obligation_id": "calc.add", "obligation_version": 1, "title": "add works", "area": "calc",
                               "family": "math", "target": {"location": "src/calc.py"}, "required": True,
                               "required_case_kinds": ["positive"], "required_original_authority": "static-read",
                               "required_fixture_authority": "unit", "required_verifier_authority": "unit",
                               "requires_contract": False, "dependency_obligation_ids": [], "residual_unknown_ids": [],
                               "unavailable_authority": [], "required_next_evidence": ["run test"], "disposition": "active"}]
        core.write_json(self.d / "acceptance.json", acc)
        charter = (self.d / "charter.md").read_text(encoding="utf-8")
        charter = charter.replace("{{작업 이름}}", "add").replace("| task_size | {{small / medium / long}} |", "| task_size | medium |")
        charter = charter.replace("| Q1 | {{확인 가능한 질문}} | {{yes / no}} | {{예: primary-source / observed}} | {{어디까지 찾아볼 것인가}} | open | |",
                                  f"| Q1 | add(1,2)==3 인가 | yes | controlled-replay / observed | src | answered | {verifier_evidence} |")
        charter = core.PH_RE.sub("없음", charter)
        (self.d / "charter.md").write_text(charter, encoding="utf-8")
        core.freeze_acceptance(self.root, "user")
        path = self.root / "src" / "calc.py"
        clo = core.load_json(self.d / "closure.json")
        clo.update({
            "bindings": [{"obligation_id": "calc.add", "owner": {"path": "src/calc.py", "symbol": "add", "owner_sha256": core.sha256_file(path)},
                          "contract": {}, "original_cases": [{"kind": "positive", "authority": "static-read", "evidence_id": self.read_ev, "location": "src/calc.py:1"}],
                          "fixtures": [{"fixture_id": "p", "case_kind": "positive", "authority": "unit", "evidence_ids": [verifier_evidence]}],
                          "verifier": {"verifier_id": "v", "command": "python -c ...", "authority": "unit", "status": "pass",
                                       "result_evidence_id": verifier_evidence, "enumerated_obligation_ids": ["calc.add"],
                                       "nondeterminism": {"mode": "none", "specification": "deterministic"}}}],
            "stage_results": [{"stage": "verify-closure", "check": "의무 닫힘 확인", "status": "pass", "evidence_ids": [verifier_evidence],
                               "capability_issue": None, "next_action": None}],
            "claims": answers or [],
            "gate": {"epistemic_cue_present": True}})
        core.write_json(self.d / "closure.json", clo)

    def run_task(self):
        self.register("Read", "Bash")
        env = {"TASK_HARNESS_DESTRUCTIVE": "allow"}
        path = str(self.root / "src" / "calc.py")
        self.pre("Read", {"file_path": path}, extra_env=env)
        _, out, _ = self.post("Read", {"file_path": path}, {"content": "def add"}, tool_use_id="r1")
        self.read_ev = core.EV_RE.search(out["hookSpecificOutput"]["additionalContext"]).group(0)
        self.pre("Bash", {"command": "python -c test"}, extra_env=env)
        _, out, _ = self.post("Bash", {"command": "python -c test"}, {"stdout": "3", "exit_code": 0}, tool_use_id="b1")
        return core.EV_RE.search(out["hookSpecificOutput"]["additionalContext"]).group(0)

    def test_stop_blocks_until_final_check_passes_then_allows(self):
        test_ev = self.run_task()
        _, out, _ = self.hook("stop", {"hook_event_name": "Stop", "stop_hook_active": False})
        self.assertEqual(out["decision"], "block")
        self.fill(test_ev)
        result = core.run_check(self.root, final=True)
        self.assertEqual(result["status"], "pass", core.format_report(result))
        self.assertEqual(result["gate_measurement"]["action_sequence"], ["Read", "Bash"])
        _, out, _ = self.hook("stop", {"hook_event_name": "Stop", "stop_hook_active": True})
        self.assertIsNone(out)
        self.assertTrue((self.d / "final-report.json").exists())

    def test_condition_claim_passes_without_copying_the_output(self):
        test_ev = self.run_task()
        self.fill(test_ev,
                  claims=[{"id": "tests-pass", "expected": {"kind": "condition", "check": "stdout is 3"},
                           "source": {"operation": "Bash", "authority": "controlled-replay", "confidence": "observed", "select": "/stdout"}}],
                  answers=[{"id": "tests-pass", "value": "passed", "evidence_id": test_ev, "confidence": "observed", "authority": "controlled-replay"}])
        result = core.run_check(self.root, final=True)
        self.assertEqual(result["status"], "pass", core.format_report(result))
        self.assertIn("condition_needs_review", {f["reason_code"] for f in result["findings"]})

    def test_derived_evidence_cannot_close_a_verifier(self):
        test_ev = self.run_task()
        derived, _ = core.record_evidence(self.root, {"tool": "task-harness", "operation": "summary", "subject": None,
                                                      "subject_unavailable_reason": "derivation", "result": {"ok": True},
                                                      "confidence": "derived", "authority": "analyst-inference",
                                                      "evidence_links": [test_ev], "untrusted_content": False},
                                          {"source": "mcp:evidence_add_derived"})
        self.fill(derived)
        codes = {f["reason_code"] for f in core.run_check(self.root, final=True)["findings"]}
        self.assertIn("verifier_result_not_observed", codes)

    def test_weaker_verifier_and_changed_owner_fail(self):
        test_ev = self.run_task()
        self.fill(test_ev)
        clo = core.load_json(self.d / "closure.json")
        clo["bindings"][0]["verifier"]["authority"] = "static-read"
        core.write_json(self.d / "closure.json", clo)
        (self.root / "src" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
        codes = {f["reason_code"] for f in core.run_check(self.root, final=True)["findings"]}
        self.assertTrue({"verifier_authority_too_low", "owner_digest_mismatch"} <= codes)

    def test_declare_incomplete_allows_stop_and_cap_limits_blocking(self):
        self.run_task()
        for _ in range(3):
            _, out, _ = self.hook("stop", {"hook_event_name": "Stop", "stop_hook_active": True})
            self.assertEqual(out["decision"], "block")
        _, out, _ = self.hook("stop", {"hook_event_name": "Stop", "stop_hook_active": True})
        self.assertIsNone(out)
        self.assertIn("stopped_without_pass", core.load_state(self.root))
        core.declare_incomplete(self.root, "cannot finish")
        _, out, _ = self.hook("stop", {"hook_event_name": "Stop", "stop_hook_active": False})
        self.assertIsNone(out)


class E2ERegressionTests(HarnessCase):
    """Defects found in the first Haiku E2E run."""

    def test_bash_writing_harness_templates_is_not_a_task_action_or_evidence(self):
        self.register("Bash")
        cmd = "python - <<'EOF'\nopen('.harness/charter.md','w').write('x')\nEOF"
        self.pre("Bash", {"command": cmd}, extra_env={"TASK_HARNESS_DESTRUCTIVE": "allow"})
        self.post("Bash", {"command": cmd}, {"stdout": "charter written"})
        self.assertEqual(core.read_jsonl(self.d / "evidence.jsonl"), [])
        self.assertFalse(core.read_jsonl(self.d / "calls.jsonl")[0]["task_action"])

    def test_bash_reading_skill_docs_is_not_a_task_action(self):
        self.assertFalse(core.is_task_action(self.root, "Bash", {"command": "cd .claude/skills/task-harness && cat guides/acceptance.md"}))
        self.assertTrue(core.is_task_action(self.root, "Bash", {"command": "python -m unittest discover -s tests"}))

    def test_denied_and_skill_doc_calls_are_not_actions(self):
        self.pre("Bash", {"command": "ls"})
        self.register("Read")
        self.pre("Read", {"file_path": str(core.GUIDES / "acceptance.md")})
        self.pre("Read", {"file_path": str(self.root / "src" / "calc.py")})
        gate = core.hook_gate(self.root)
        self.assertEqual((gate["first_action"], gate["action_sequence"], gate["denied_calls"]), ("Read", ["Read"], ["Bash"]))

    def test_select_slash_is_rejected_and_condition_claims_do_not_need_identical_text(self):
        acc = {"claims": [{"id": "c", "expected": {"kind": "condition", "check": "ok"},
                           "source": {"operation": "Bash", "authority": "controlled-replay", "confidence": "observed", "select": "/"}}]}
        errors, _ = core.validate_acceptance(acc, set())
        self.assertTrue(any("use \"\" for the whole result" in m for _, m in errors))


class McpServerTests(unittest.TestCase):
    def test_initialize_list_and_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "TASK_HARNESS_KEY_DIR": str(Path(tmp) / "keys")}
            msgs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "harness_status", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "harness_init", "arguments": {"size": "small"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "evidence_add_derived", "arguments": {
                    "operation": "x", "result": 1, "confidence": "derived", "links": ["ev_" + "0" * 64]}}},
            ]
            p = subprocess.run([sys.executable, str(SCRIPTS / "mcp_server.py"), "--root", tmp],
                               input="\n".join(json.dumps(m) for m in msgs).encode("utf-8"), capture_output=True, env=env)
            replies = {r["id"]: r for r in map(json.loads, p.stdout.decode("utf-8").splitlines())}
            self.assertEqual(set(replies), {1, 2, 3, 4, 5})
            self.assertLessEqual(len(replies[1]["result"]["instructions"]), 4096)
            self.assertIn("harness_check", {t["name"] for t in replies[2]["result"]["tools"]})
            self.assertFalse(replies[3]["result"]["structuredContent"]["initialised"])
            self.assertEqual(replies[4]["result"]["structuredContent"]["task_size"], "small")
            self.assertTrue(replies[5]["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
