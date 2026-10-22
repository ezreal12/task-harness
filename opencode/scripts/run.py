#!/usr/bin/env python3
"""Run one non-interactive opencode task under task-harness, applying the Stop decision between runs.

  python run.py --project <dir> [--model provider/model] [--agent name] [--max-rounds 6] [--log <file>]
                [--opencode <path to the opencode 1.x executable>] [--auto] <prompt>

`opencode run` returns when the session first goes idle. omO runs the Stop hook at that moment and tries to continue
the session with the block reason, but the process is already exiting, so the reason is never delivered (checked with
opencode 1.19.3 and omO 5.1.10). This driver sets TASK_HARNESS_STOP_VIA=driver, which turns the Stop hook into a log
entry, and after each run makes the same decision the hook would make (hook_logic.stop: final check, declared
incomplete, block cap). While stopping is blocked it continues the same session (`opencode run -s <id>`) with the
block reason as the next message.

opencode's own permission rules still apply. In `opencode run`, a rule set to "ask" is rejected because nobody can
answer it; --auto passes opencode's --auto, which approves every request that is not explicitly denied.

Exit code: 0 when the final check passed or the work was declared incomplete, 3 when the run ended without either,
1 when opencode failed to start a session.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "core" / "scripts"))
import harness_core as core  # noqa: E402
import hook_logic  # noqa: E402


def run_once(exe, project, message, args, session_id, log):
    cmd = [*exe, "run", "--format", "json", "--dir", str(project)]
    if args.model:
        cmd += ["--model", args.model]
    if args.agent:
        cmd += ["--agent", args.agent]
    if args.auto:
        cmd.append("--auto")
    if session_id:
        cmd += ["--session", session_id]
    cmd.append(message)
    env = {**os.environ, "TASK_HARNESS_STOP_VIA": "driver"}
    proc = subprocess.Popen(cmd, cwd=project, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    found = session_id
    for raw in proc.stdout:
        line = raw.decode("utf-8", errors="replace").lstrip("﻿").rstrip()
        if not line:
            continue
        log.write(line + "\n")
        log.flush()
        try:
            found = found or json.loads(line).get("sessionID")
        except json.JSONDecodeError:
            pass
    stderr = proc.stderr.read().decode("utf-8", errors="replace")
    code = proc.wait()
    if stderr.strip():
        log.write(json.dumps({"type": "driver_stderr", "text": stderr[-4000:]}, ensure_ascii=False) + "\n")
    return code, found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", required=True)
    parser.add_argument("--model")
    parser.add_argument("--agent")
    parser.add_argument("--max-rounds", type=int, default=6, help="upper bound on opencode runs, including the first")
    parser.add_argument("--log", help="JSON event log (default: <project>/.harness-run.jsonl)")
    parser.add_argument("--opencode", help="opencode 1.x executable (default: opencode on PATH); a .py file runs with this Python")
    parser.add_argument("--auto", action="store_true",
                        help="pass opencode --auto: approve opencode permission requests that are not explicitly denied")
    parser.add_argument("prompt")
    args = parser.parse_args()
    if args.max_rounds < 1:
        parser.error("--max-rounds must be at least 1")
    project = Path(args.project).resolve()
    found = args.opencode or shutil.which("opencode")
    if found is None:
        print("opencode is not on PATH", file=sys.stderr)
        return 1
    exe = [sys.executable, found] if found.endswith(".py") else [found]
    log_path = Path(args.log) if args.log else project / ".harness-run.jsonl"
    rounds, session_id, message, outcome = [], None, args.prompt, "no-harness"
    with open(log_path, "a", encoding="utf-8") as log:
        for n in range(1, args.max_rounds + 1):
            log.write(json.dumps({"type": "driver_round", "round": n, "message": message[:2000]}, ensure_ascii=False) + "\n")
            code, session_id = run_once(exe, project, message, args, session_id, log)
            rounds.append({"round": n, "exit_code": code})
            if session_id is None:
                print(json.dumps({"outcome": "no-session", "rounds": rounds}, ensure_ascii=False))
                return 1
            root = core.find_root(project)
            if root is None:
                outcome = "no-harness"
                break
            block, reason, outcome = hook_logic.stop(root, {"session_id": session_id, "cwd": str(project)}, core.OPENCODE,
                                                     source="driver")
            if not block:
                break
            rounds[-1]["stop_blocked"] = True
            message = reason
        else:
            outcome = "round-limit"
            if root is not None:
                core.update_state(root, lambda s: s.__setitem__(
                    "stopped_without_pass", {"at": core.now(), "reason": f"run.py round limit {args.max_rounds}"}))
                hook_logic.log(root, {"event": "Stop", "source": "driver", "decision": "allow",
                                      "reason": f"round limit {args.max_rounds} reached; final check still fails"})
    print(json.dumps({"outcome": outcome, "session_id": session_id, "rounds": rounds, "log": str(log_path)}, ensure_ascii=False))
    return 0 if outcome in ("final-pass", "declared-incomplete", "no-harness") else 3


if __name__ == "__main__":
    sys.exit(main())
