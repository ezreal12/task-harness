#!/usr/bin/env python3
"""opencode 1.x hooks for task-harness, run by omO (oh-my-openagent) from .claude/settings.json.

  python hooks.py pre  [--root DIR]   PreToolUse   deny direct edits of harness records and record the call
  python hooks.py post [--root DIR]   PostToolUse  record the real tool input and output as signed evidence
  python hooks.py stop [--root DIR]   Stop         block stopping until the final check passes

opencode itself has no Claude Code hooks. omO's claude-code-hooks bridge reads .claude/settings.json and runs these
commands from opencode's plugin events. What the bridge does differently from Claude Code (checked in omO 5.1.10,
dist/index.js) and how this adapter handles it:

- Tool names arrive in PascalCase ("bash" -> "Bash", "task-harness_harness_status" -> "TaskHarnessHarnessStatus").
  Registry lookups compare names without case, "-", "_" and spaces.
- Tool input keys arrive in snake_case ("filePath" -> "file_path").
- A hook that exits with code 1 lets the call run: the bridge only blocks on "deny" or exit code 2. This adapter
  exits with code 2 when it denies a call or cannot decide.
- In a project that is not a git repository, the bridge gives the bash PreToolUse hook "/" as both cwd and
  CLAUDE_PROJECT_DIR (other tools get the project folder). install.py writes the project folder into the hook
  command as --root, which is used when the payload's folder has no .harness/.
- No hook runs when a tool fails, so failed calls leave a "pre" record without a result (counted in the check).
- MCP tool results reach PostToolUse without their output.
- Stop runs on session.idle and continues the session by sending the block reason as a new prompt. `opencode run`
  exits at the first idle, so non-interactive runs use opencode/scripts/run.py, which sets TASK_HARNESS_STOP_VIA=driver
  and applies the same stop decision itself.

Calls that do not come from omO (Claude Code runs the same settings file) carry no hook_source and are ignored.
"""
import argparse
import json
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "scripts"))
import harness_core as core  # noqa: E402
import hook_logic  # noqa: E402

PLATFORM = core.OPENCODE
BRIDGE_SOURCE = "opencode-plugin"


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def deny(reason):
    """Exit code 2 with the reason on stderr is the bridge's plain blocking path; it does not depend on JSON parsing."""
    print(reason, file=sys.stderr)
    return 2


def on_pre(root, data):
    decision, reason = hook_logic.pre(root, data, PLATFORM)
    if decision == "deny":
        return deny(reason)
    return 0


def mcp_output_missing(data):
    response = data.get("tool_response")
    return isinstance(response, dict) and "output" not in response


def on_post(root, data):
    limitations = []
    if mcp_output_missing(data):
        limitations.append("the omO bridge passed no output for this call (MCP tool results reach hooks without their content)")
    note = hook_logic.post(root, data, PLATFORM, failed=False, limitations=limitations)
    if note:
        emit({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": note}})
    return 0


def on_stop(root, data):
    if os.environ.get("TASK_HARNESS_STOP_VIA") == "driver":
        hook_logic.log(root, {"event": "Stop", "source": "hook", "decision": "deferred",
                              "reason": "opencode/scripts/run.py decides stopping for this run"})
        return 0
    block, reason, _ = hook_logic.stop(root, data, PLATFORM)
    if block:
        emit({"decision": "block", "reason": reason})
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["pre", "post", "stop"])
    parser.add_argument("--root", help="project folder, used when the hook payload names a folder without .harness/")
    # Accepted and ignored so that hook commands written by earlier versions keep working.
    parser.add_argument("--destructive", choices=["ask", "allow", "deny"], help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        if args.mode == "pre":
            return deny(f"task-harness could not read the hook input: {exc}")
        return 0
    if data.get("hook_source") != BRIDGE_SOURCE:
        return 0
    root = None
    try:
        root = hook_logic.resolve_root(data)
        if root is None and args.root:
            root = core.find_root(args.root)
        if root is None:
            return 0
        if args.mode == "pre":
            return on_pre(root, data)
        if args.mode == "post":
            return on_post(root, data)
        return on_stop(root, data)
    except Exception as exc:
        try:
            if root is not None:
                hook_logic.log(root, {"event": f"hook-error:{args.mode}", "error": str(exc), "trace": traceback.format_exc(limit=5)})
        except Exception:
            pass
        if args.mode == "pre":
            return deny(f"task-harness hook failed: {exc}")
        print(f"task-harness {args.mode} hook failed: {exc}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
