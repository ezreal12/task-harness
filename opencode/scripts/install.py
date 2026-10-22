#!/usr/bin/env python3
"""Install task-harness into one opencode 1.x project. opencode 2.x is not supported.

  python install.py --project <dir> [--destructive ask|allow|deny] [--link-skill] [--check] [--dry-run]

Writes (merging with existing content, after a timestamped backup):
  <project>/.claude/settings.json   PreToolUse, PostToolUse and Stop hooks. opencode does not read this file;
                                    omO (oh-my-openagent) reads it and runs the hooks (claude_code.hooks, on by default).
  <project>/opencode.json           the task-harness stdio MCP server (opencode's own "mcp" section)
  <project>/.opencode/skills/task-harness   link to the opencode skill folder (with --link-skill)

--check runs `opencode --version` and `opencode debug config` in the project and stops with an error when opencode is
not 1.x, when no omO plugin is configured, or when omO's claude_code.hooks is turned off.
Running it again replaces only the task-harness entries of this platform.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS.parent
CORE_SCRIPTS = SKILL_DIR.parent / "core" / "scripts"
MARKER = "task-harness"
EVENTS = {"PreToolUse": "pre", "PostToolUse": "post", "Stop": "stop"}
OMO_PACKAGES = ("oh-my-openagent", "oh-my-opencode")


def load(path):
    if not path.exists():
        return {}
    with open(path, encoding="utf-8-sig") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"{path} is not plain JSON ({exc}); add the task-harness entries by hand or remove the comments")


def backup(path):
    if path.exists():
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copyfile(path, path.with_name(f"{path.name}.bak-{stamp}"))


def python_exe():
    return Path(sys.executable).as_posix()


def hook_command(mode, destructive):
    command = f'"{python_exe()}" "{(SCRIPTS / "hooks.py").as_posix()}" {mode}'
    if mode == "pre" and destructive:
        command += f" --destructive {destructive}"
    return command


def is_own_hook(command):
    command = command.replace("\\", "/")
    return MARKER in command and "/opencode/scripts/hooks.py" in command


def merged_settings(settings, destructive):
    hooks = settings.setdefault("hooks", {})
    for event, mode in EVENTS.items():
        groups = [g for g in hooks.get(event, []) if not any(is_own_hook(h.get("command", "")) for h in g.get("hooks", []))]
        entry = {"hooks": [{"type": "command", "command": hook_command(mode, destructive)}]}
        if event != "Stop":
            entry = {"matcher": "*", **entry}
        groups.append(entry)
        hooks[event] = groups
    return settings


def merged_opencode(config, project, destructive):
    config.setdefault("$schema", "https://opencode.ai/config.json")
    server = {"type": "local", "enabled": True,
              "command": [python_exe(), (CORE_SCRIPTS / "mcp_server.py").as_posix(), "--root", Path(project).resolve().as_posix(),
                          "--platform", "opencode"]}
    if destructive:
        server["environment"] = {"TASK_HARNESS_DESTRUCTIVE": destructive}
    config.setdefault("mcp", {})[MARKER] = server
    return config


def link_skill(project):
    target = Path(project) / ".opencode" / "skills" / MARKER
    if target.exists():
        return f"exists: {target}"
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(SKILL_DIR)], check=True, capture_output=True)
    else:
        target.symlink_to(SKILL_DIR, target_is_directory=True)
    return f"linked: {target} -> {SKILL_DIR}"


def run_opencode(args, project):
    exe = shutil.which("opencode")
    if exe is None:
        raise SystemExit("opencode is not on PATH")
    p = subprocess.run([exe, *args], cwd=project, capture_output=True, timeout=180)
    return p.returncode, p.stdout.decode("utf-8", errors="replace"), p.stderr.decode("utf-8", errors="replace")


def check(project):
    """Return a list of problems that stop the harness from working in this project."""
    problems = []
    _, out, err = run_opencode(["--version"], project)
    version = (out or err).strip()
    m = re.match(r"(\d+)\.", version)
    if not m or m.group(1) != "1":
        problems.append(f"opencode version is '{version}'; task-harness supports opencode 1.x only")
    code, out, err = run_opencode(["debug", "config"], project)
    if code != 0:
        return problems + [f"`opencode debug config` failed: {err.strip()[:300]}"]
    config = json.loads(out.lstrip("﻿"))
    plugins = [str(p) for p in config.get("plugin", [])]
    if not any(any(pkg in p for pkg in OMO_PACKAGES) for p in plugins):
        problems.append("no omO plugin (oh-my-openagent / oh-my-opencode) in the resolved opencode config; "
                        "without it the hooks in .claude/settings.json never run")
    if (config.get("claude_code") or {}).get("hooks") is False:
        problems.append("claude_code.hooks is false; omO will not run .claude/settings.json hooks")
    if MARKER not in (config.get("mcp") or {}):
        problems.append("the task-harness MCP server is not in the resolved config")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", required=True)
    parser.add_argument("--destructive", choices=["ask", "allow", "deny"],
                        help="how PreToolUse treats destructive tools; in opencode ask behaves as deny (no approval prompt)")
    parser.add_argument("--link-skill", action="store_true")
    parser.add_argument("--check", action="store_true", help="verify opencode 1.x, omO and the MCP entry after writing")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    project = Path(args.project).resolve()
    settings_path = project / ".claude" / "settings.json"
    config_path = project / "opencode.json"
    settings = merged_settings(load(settings_path), args.destructive)
    config = merged_opencode(load(config_path), project, args.destructive)
    if args.dry_run:
        print(json.dumps({"settings": {"path": str(settings_path), "content": settings},
                          "opencode": {"path": str(config_path), "content": config}}, ensure_ascii=False, indent=2))
        return 0
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    backup(settings_path)
    backup(config_path)
    settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {settings_path}")
    print(f"wrote {config_path}")
    if args.link_skill:
        print(link_skill(project))
    if args.check:
        problems = check(project)
        for p in problems:
            print(f"problem: {p}", file=sys.stderr)
        if problems:
            return 1
        print("check: opencode 1.x, omO plugin with claude_code hooks, task-harness MCP server")
    return 0


if __name__ == "__main__":
    sys.exit(main())
