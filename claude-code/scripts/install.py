#!/usr/bin/env python3
"""Install task-harness into one Claude Code project.

  python install.py --project <dir> [--destructive ask|allow|deny] [--link-skill] [--dry-run]

Writes (merging with existing content, after a timestamped backup):
  <project>/.claude/settings.json   PreToolUse, PostToolUse, PostToolUseFailure and Stop hooks
  <project>/.mcp.json               the task-harness stdio MCP server
  <project>/.claude/skills/task-harness   link to the claude-code skill folder (with --link-skill)
Running it again replaces only the task-harness entries of this platform.
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS.parent
CORE_SCRIPTS = SKILL_DIR.parent / "core" / "scripts"
MARKER = "task-harness"
EVENTS = {"PreToolUse": "pre", "PostToolUse": "post", "PostToolUseFailure": "failure", "Stop": "stop"}


def load(path):
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def backup(path):
    if path.exists():
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copyfile(path, path.with_name(f"{path.name}.bak-{stamp}"))


def hook_command(mode):
    return f'"{Path(sys.executable).as_posix()}" "{(SCRIPTS / "hooks.py").as_posix()}" {mode}'


def is_own_hook(command):
    """This platform's task-harness hook, including the v0.2 layout (task-harness/scripts/hooks.py)."""
    command = command.replace("\\", "/")
    return MARKER in command and "hooks.py" in command and "/opencode/scripts/" not in command


def merged_settings(settings, destructive):
    hooks = settings.setdefault("hooks", {})
    for event, mode in EVENTS.items():
        groups = [g for g in hooks.get(event, []) if not any(is_own_hook(h.get("command", "")) for h in g.get("hooks", []))]
        entry = {"hooks": [{"type": "command", "command": hook_command(mode), "timeout": 60}]}
        if event != "Stop":
            entry = {"matcher": "*", **entry}
        groups.append(entry)
        hooks[event] = groups
    if destructive:
        settings.setdefault("env", {})["TASK_HARNESS_DESTRUCTIVE"] = destructive
    return settings


def merged_mcp(config, project):
    config.setdefault("mcpServers", {})[MARKER] = {
        "type": "stdio", "command": Path(sys.executable).as_posix(),
        "args": [(CORE_SCRIPTS / "mcp_server.py").as_posix(), "--root", Path(project).resolve().as_posix(),
                 "--platform", "claude-code"],
    }
    return config


def link_skill(project):
    target = Path(project) / ".claude" / "skills" / MARKER
    if target.exists():
        return f"exists: {target}"
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(SKILL_DIR)], check=True, capture_output=True)
    else:
        target.symlink_to(SKILL_DIR, target_is_directory=True)
    return f"linked: {target} -> {SKILL_DIR}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", required=True)
    parser.add_argument("--destructive", choices=["ask", "allow", "deny"],
                        help="how PreToolUse treats destructive tools; allow means the operator pre-approves them")
    parser.add_argument("--link-skill", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    project = Path(args.project).resolve()
    settings_path = project / ".claude" / "settings.json"
    mcp_path = project / ".mcp.json"
    settings = merged_settings(load(settings_path), args.destructive)
    mcp = merged_mcp(load(mcp_path), project)
    if args.dry_run:
        print(json.dumps({"settings": {"path": str(settings_path), "content": settings},
                          "mcp": {"path": str(mcp_path), "content": mcp}}, ensure_ascii=False, indent=2))
        return 0
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    backup(settings_path)
    backup(mcp_path)
    settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mcp_path.write_text(json.dumps(mcp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {settings_path}")
    print(f"wrote {mcp_path}")
    if args.link_skill:
        print(link_skill(project))
    return 0


if __name__ == "__main__":
    sys.exit(main())
