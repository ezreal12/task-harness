#!/usr/bin/env python3
"""Claude Code hooks for task-harness.

  python hooks.py pre       PreToolUse          deny unregistered tools and direct edits of harness records
  python hooks.py post      PostToolUse         record the real tool input and output as signed evidence
  python hooks.py failure   PostToolUseFailure  record the failed call as evidence
  python hooks.py stop      Stop                block stopping until the final check passes

The hooks do nothing when the project has no .harness/ directory. omO (oh-my-openagent) also runs the hooks in
.claude/settings.json inside opencode; those calls carry hook_source "opencode-plugin" and are left to
opencode/scripts/hooks.py.
"""
import json
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "scripts"))
import harness_core as core  # noqa: E402
import hook_logic  # noqa: E402

PLATFORM = core.CLAUDE_CODE


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def on_pre(root, data):
    decision, reason = hook_logic.pre(root, data, PLATFORM, os.environ.get("TASK_HARNESS_DESTRUCTIVE", "ask"))
    if decision:
        emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                     "permissionDecisionReason": reason}})


def on_post(root, data, failed):
    note = hook_logic.post(root, data, PLATFORM, failed)
    if note:
        emit({"hookSpecificOutput": {"hookEventName": "PostToolUseFailure" if failed else "PostToolUse",
                                     "additionalContext": note}})


def on_stop(root, data):
    block, reason, _ = hook_logic.stop(root, data, PLATFORM)
    if block:
        emit({"decision": "block", "reason": reason})


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        if mode == "pre":
            emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": f"task-harness could not read the hook input: {exc}"}})
            return 0
        print(f"task-harness {mode} hook could not read its input: {exc}", file=sys.stderr)
        return 1
    if data.get("hook_source") == "opencode-plugin":
        return 0
    root = hook_logic.resolve_root(data)
    if root is None:
        return 0
    try:
        if mode == "pre":
            on_pre(root, data)
        elif mode == "post":
            on_post(root, data, failed=False)
        elif mode == "failure":
            on_post(root, data, failed=True)
        elif mode == "stop":
            on_stop(root, data)
        else:
            print(f"unknown hook mode: {mode}", file=sys.stderr)
            return 1
    except Exception as exc:
        try:
            hook_logic.log(root, {"event": f"hook-error:{mode}", "error": str(exc), "trace": traceback.format_exc(limit=5)})
        except Exception:
            pass
        if mode == "pre":
            emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                         "permissionDecisionReason": f"task-harness hook failed: {exc}"}})
            return 0
        print(f"task-harness {mode} hook failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
